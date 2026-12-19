# Architecture

```
 Sampling station                 Server (laptop / BFAR PC)                                   Browser
┌──────────────────────┐        ┌─────────────────────────────────────────────────────────┐  ┌──────────────────────┐
│ phone on a stand      │ photo  │ api.py ─ auth.py (session cookie, single operator)      │  │ React SPA            │
│ plain surface         │───────►│   │                                                     │  │ Home, Scan, Ponds,   │
│ facility scale, ruler │ W, L   │ services.py                                             │◄►│ History, Settings,   │
└──────────────────────┘        │   ├─ vision/pipeline.py + counting.py                   │  │ Results & accuracy   │
                                 │   │    auto capture: quality + YOLO11s-seg + YOLOv8s    │  │                      │
                                 │   │      0 fish -> quality tips (nothing saved)         │  │                      │
                                 │   │      1 fish -> single screening (Side A -> Side B)  │  │                      │
                                 │   │      2+ fish -> crowded dedupe, outlines, #1..#N    │  │                      │
                                 │   ├─ rules/  pure, unit-tested                          │  │                      │
                                 │   │    weight (OLS, backward elimination, grouped CV)   │  │                      │
                                 │   │    health (K, fish and pond status)                 │  │                      │
                                 │   │    harvest (size, CV, SGR, degree-2 growth, ready)  │  │                      │
                                 │   │    evaluation (κ_w, Needs-action recall, errors)    │  │                      │
                                 │   └─ db.py  SQLite (WAL) + batch_checks + uploads/      │  │                      │
                                 └─────────────────────────────────────────────────────────┘  └──────────────────────┘
```

## Smart Auto-Detect Capture (`POST /api/rounds/{id}/capture`)

New sampling rounds default to `capture_mode = 'auto'` (legacy `'single'` and `'batch'` rounds remain fully supported). There is no sampling board; length and weight come only from the ruler and scale values the operator enters.

1. **Image load & quality** (`vision/quality.py`): enforces EXIF orientation, pixel cap (`50 MP`, decompression-bomb guard), raw long-side cap (`4096 px`), and checks sharpness (Laplacian variance ≥ 60), exposure (mean 50–215), and glare (≤ 8 % blown-out pixels). Quality issues are recorded in `result_json.quality` (contributing to the image-quality retake rate across distinct raw photos) while keeping `p.ok = 1` so screening still completes.
2. **Segmentation & crowded-scene post-processing** (`vision/segmentation.py` + `vision/counting.py`):
   - `YOLO11s-seg` (`backend/models/yolo11s_batch_seg.pt`, 1 class: `tilapia`) runs with `retina_masks=True` on a `<= 1280 px` downscaled copy and rescales boxes/polygons back to photo pixels.
   - `counting.postprocess()` deduplicates overlapping masks/boxes (mask IoU ≥ 0.50, smaller-mask containment ≥ 0.70, box overlap ≥ 0.85), suppresses specks (`< 0.4 %`) and small low-confidence fragments (`< max(2.5 %, 20 % of largest)` when `conf < 0.90`) using box area only (protecting sparse real masks), merges split body+tail masks inside a large confident whole-fish screener box (`>= 25 %`), and rescues a disjoint multi-fish fragment only when `>= 2` fish are already kept.
3. **Auto-routing** (`counting.route()`):
   - **0 fish** (neither segmenter nor screener detects tilapia): returns `detected_mode: "none"` with actionable photo quality tips and persists nothing.
   - **1 fish** (or close-up screener hit when segmenter returns 0/edge clutter): runs single-fish screening (`process_photo`), creates `F01`, `F02`, … with Side A populated, and prompts for **Side B** (`POST /api/fish/{fish_id}/photos/B`, merged via `pipeline.merge_sides`).
   - **2+ distinct tilapia**: runs `process_batch_photo()` (mask-isolated per-fish screening, polygon outlines, non-overlapping `#1..#N` tag placement via `counting.place_tags`), creates `B<n>-01..` records, and inserts a `batch_checks` row for hand-count comparison.
4. **Per-capture override** (`POST /api/rounds/{id}/capture/{capture_id}/reroute`): re-runs the stored raw photo as `'single'` or `'batch'` without re-picking the file (refuses single→batch with HTTP 409 if Side B already exists).

All capture, batch, and photo inference runs in a worker thread (`run_in_threadpool`), off the FastAPI event loop, with `_round_lock`, `_restore_gen`, and `.pending/` atomic staging.

## Hand-Count Comparison & Evaluation

- `PATCH /api/rounds/{id}/batches/{batch_id}` records `hand_count` (`0..10000` or `null`) and optional `note` on both **draft** and **completed** rounds.
- `GET /api/rounds/{id}` merges live `batch_checks` into `batches` for both draft and completed rounds.
- `GET /api/evaluation` aggregates `batch_counting` (`n_batches`, `mae`, `rmse`, `exact_match_rate`, `mean_bias`, `rows`), distinct-photo `retakes`, and `deployed_models` provenance.
- `backend/scripts/eval_unseen.py` evaluates either deployed model on unseen local photo folders without fabricating numbers.

## Per-fish and per-round rules (paper Figure 11)

- Weight: `predict(active model, L, A)`. The provisional power curve is used until a fit exists.
- K = 100·W/L³ from manual scale weight and ruler length (or board-era photo estimates).
- Fish status: Healthy with K in range is Normal. Low or high K, or a defect below `referral_conf`, is Watch. A defect at or above `referral_conf` is Needs action.
- Pond health: any Needs-action fish, or a Watch/Needs-action share ≥ `pond_refer_share`, gives Needs action; ≥ `pond_watch_share` gives Watch.
- Readiness: five indicators (share at target ≥ Ready share, CV ≤ max, growth, mean K in range, DOC ≥ usual start) with Normal health clearance.
- Completing a round stores an **assessment snapshot** so later cutoff edits do not rewrite past assessments.

## Data

`users` (single `operator` account), `ponds`, `rounds` (draft/completed, `capture_mode`: `auto`/`single`/`batch`, snapshot, optional pond checks), `fish`, `photos` (side, current flag, pipeline result & `inference_ms`), `batch_checks` (`round_id`, `batch_id`, `system_count`, `hand_count`, `note`, `updated_at`), `weight_models`, `settings` (cutoffs including `batch_seg_conf`, confirmed flag, `session_epoch`), `threshold_history`, `content` (FAQs, About Us). Demo rows carry `source='demo'`.
