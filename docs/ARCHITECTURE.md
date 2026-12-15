# Architecture

```
 Sampling station                 Server (laptop / BFAR PC)                                   Browser
┌──────────────────────┐        ┌─────────────────────────────────────────────────────────┐  ┌──────────────────────┐
│ phone on a stand      │ photo  │ api.py ─ auth.py (session cookie, single operator)      │  │ React SPA            │
│ plain surface         │───────►│   │                                                     │  │ Home, Scan, Ponds,   │
│ facility scale, ruler │ W, L   │ services.py                                             │◄►│ Settings, Results &  │
└──────────────────────┘        │   ├─ vision/pipeline.py  (per photo)                     │  │ accuracy             │
                                 │   │    single: quality (notes) → screening (whole photo)│  │                      │
                                 │   │    batch: segmentation → per-fish masked screening  │  │                      │
                                 │   │    → annotated photo; merge_sides (both photos)     │  └──────────────────────┘
                                 │   ├─ rules/  pure, unit-tested                          │
                                 │   │    weight (OLS, backward elimination, grouped CV)   │
                                 │   │    health (K, fish and pond status)                 │
                                 │   │    harvest (size, CV, SGR, degree-2 growth, ready)  │
                                 │   │    evaluation (κ_w, Needs-action recall, errors)    │
                                 │   └─ db.py  SQLite (WAL) + uploads/                     │
                                 └─────────────────────────────────────────────────────────┘
```

## Per-photo pipeline, single fish (paper Figures 4, 9 and 10)

There is no sampling board. Length and weight come only from the ruler and scale values the operator enters.

1. **Quality** (`vision/quality.py`): sharpness (Laplacian variance ≥ 60), exposure (mean 50–215) and glare (≤ 8 % blown-out pixels). A problem is reported as a note under the result; the photo is still screened, and the operator can retake it while the fish is still out. Every note counts toward the retake rate.
2. **Screening** (`vision/screening.py`): Ultralytics detect weights (`backend/models/yolov8s_best.pt`) trained with the labels Healthy, Aeromonas and TiLV, run on the whole photo. The labels are translated right after the model into visible defects (Healthy, Skin erosion, Red sores); nothing downstream names a disease. Detections below `det_conf` are discarded. Within one photo a defect box wins over a Healthy box. An unavailable model means "not screened", never a made-up class.
3. **Annotated photo**: the detection boxes are drawn on a copy of the photo.
4. **Merge** (`pipeline.merge_sides`): the class is the defect class with the higher confidence if either side shows one (paper Step 10).

## Batch photo mode

A round started as **Batch photo** (`rounds.capture_mode = 'batch'`; older rounds are `'single'`) takes one photo of many fish (`POST /api/rounds/{id}/batch-photo`):

1. **Segmentation** (`vision/segmentation.py`): YOLO11s-seg (`backend/models/yolo11s_batch_seg.pt`, one class: tilapia), loaded on the first batch photo. At most 50 fish are kept, in reading order (top to bottom, then left to right).
2. **Per-fish screening** (`pipeline.process_batch_photo`): each fish's crop is screened with everything outside its mask blurred, so a neighbour cannot decide its class. Each fish becomes Healthy, Flagged or Not screened.
3. Each fish is stored as its own fish record (`B<n>-<index>`) under the batch photo; the annotated photo shows every outline with its number. `DELETE /api/rounds/{id}/batches/{batch_id}` removes a batch, its fish and only the files inside that round's folder.

Inference runs in a worker thread, off the FastAPI event loop, so other requests are not blocked.

## Per-fish and per-round rules (paper Figure 11)

- Weight: `predict(active model, L, A)`. The provisional power curve is used until a fit exists. The fitted model is the one selected by grouped CV (the degree-2 model must beat linear by at least 5 % RMSE).
- K = 100·W/L³ from the **estimated** values (paper: computed the same way at testing and use).
- Fish status: Healthy with K in range is Normal. Low or high K, or a defect below the referral cutoff, is Watch. A defect at or above the referral cutoff is Needs action.
- Pond health: any Needs-action fish, or a Watch/Needs-action share of at least `pond_refer_share`, gives Needs action. A share of at least `pond_watch_share` gives Watch.
- Readiness: five indicators (share at target ≥ Ready share, CV ≤ max, growth, mean K in range, DOC ≥ usual start). All met with Normal health gives Ready; all met with any other health gives "Size reached - health review needed". A share at least the Approaching share with 3 or more indicators met gives Approaching. Otherwise the pond is Not Ready.
- Growth: overall SGR over the completed rounds. With 5 or more rounds, a degree-2 curve over the observed days only.

Completing a round stores an **assessment snapshot**, so later changes to the cutoffs or the model don't rewrite history. Draft rounds recompute live.

## Data

`users` (single `operator` account), `ponds`, `rounds` (draft/completed, snapshot, optional pond checks), `fish` (scale W, ruler L, class, conf, L, A, est W, K, status, optional verified signs), `photos` (side, current flag for retakes, pipeline result), `weight_models` (fit results, active flag), `settings` (cutoffs, confirmed flag, session epoch), `threshold_history`, `content` (FAQs, About Us). Demo rows carry `source='demo'`.
