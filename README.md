# Tilapiers

**TILAPIERS: A Hybrid YOLOv11 Web-Based Framework for Health Monitoring and Batch Identification of Nile Tilapia**

CS 401 – Thesis 2 · Section CS42S1 · College of Computer Studies, Technological Institute of the Philippines, Quezon City (in cooperation with BFAR).
Adviser: Ms. Monaliza C. Gregorio · Instructor: Ms. Janice A. Capule.
Researchers: John Lawrence S. Castillo, Nick Jamesly M. Figuracion, Ferdinand T. Masi Jr., Julian J. Urbano.

Tilapiers is a web app for pond sampling rounds. Start a round and photograph either **one fish** (both sides) or a **group of fish** with a phone, then weigh and measure sampled fish on the facility scale and ruler. The system:

1. checks image quality and notes any problem (the photo is still screened);
2. screens it with the team's YOLO model and flags visible skin defects: **Skin erosion** (eroded skin, missing scales, pale patches), **Red sores** (bleeding sores, ulcers, reddened fins) or **Healthy** (no visible defect). It does not name a disease;
3. computes the condition factor K from the scale weight and ruler length you enter;
4. gives the fish and the pond a **Health status** (Normal / Watch / Needs action) and the pond a **Harvest readiness status** (Not Ready / Approaching / Ready, with health as a clearance check).

It screens; it does **not** diagnose, recommend treatment, or make the harvest decision. No sensors are installed at the ponds.

## What is real and what is interim

| Part | State |
|---|---|
| Login, single operator account, profile, password | Working |
| Ponds and stocking, cutoffs with a dated history, backup and restore | Working |
| Sampling round: create, upload both sides per fish, immediate output, retake, complete | Working |
| Smart Auto-Detect Capture (`POST /api/rounds/{id}/capture` + `/reroute`) | Working. New rounds default to `auto`: 1 fish routes to single-fish health screening + Side B prompt; 2+ fish routes to Tilapia-only v2 batch counting; 0 fish returns quality tips + "Treat as one fish anyway". |
| Batch photo counting (`yolo11s_batch_seg.pt` v2 sharp-background) | Working with `backend/models/yolo11s_batch_seg.pt` (20,489,764 B, SHA-256 `b6cd9b10…47d83`, confidence 0.45, NMS IoU 0.55; 2,786 group photos; held-out test 466 frames / 5,594 fish: mAP50 0.9875, mAP50-95 0.9198, P 97.41%, R 98.95%, F1 98.1%). Tilapia-only counting with aqua outlines, centered tags, and inline Hand Count comparison. |
| Image-quality check (sharpness, exposure, glare) | Working. Quality issues are recorded on each photo and tracked as distinct-photo retake rate. |
| Disease screening (`yolov8s_best.pt`) | **Working with the team's YOLOv8s** (`backend/models/yolov8s_best.pt`, 22,527,530 B, SHA-256 `b8027901…2c42`; 1,523 single-fish photos). |
| Length, weight, K | From the manual ruler and scale values. The sampling board (ArUco markers, flat-view photo measurement) was removed; rounds recorded with it keep their stored values. |
| Weight regression: linear vs degree-2, backward elimination, grouped CV | Working. A **provisional** W = a·Lᵇ curve is used until 10 or more fish with scale weights exist and you press *Fit* in Settings. |
| Health and Harvest readiness rules | Working. **Cutoffs are provisional** until marked confirmed with BFAR in Settings. |
| Optional verified checks on fish and rounds | Working |
| Results & accuracy (Evaluation): paper Tables 10 and 11, training curve, weight-model table, κ_w agreement, Needs-action recall, length and weight error, retake rate, CSV export (all or per round) | Working |
| FAQs, About Us (editable in Settings) | Working |

**Differences from the paper (temporary):** local SQLite and file storage instead of a cloud database; YOLOv8s instead of YOLO26s for screening (YOLOv8s ranked first in four of the five weightings in Table 11); manual ruler and scale measurements instead of photo measurement.

## Run the demo (for the panel)

Requirements: Windows, Python 3.12, Node 20+. The screening model `backend/models/yolov8s_best.pt` is included in the repo.

```powershell
powershell -ExecutionPolicy Bypass -File .\run-demo.ps1          # add -Reset for a fresh demo database
```

Open http://127.0.0.1:8000. The script also prints the laptop's address, so a phone on the same Wi-Fi can open it and take photos with its camera.

Demo mode uses one operator account: **`operator`** / **`operator123`** (click **Use demo account** on the login page).

Demo mode seeds two ponds with completed rounds (all marked **Demo data**). Pond 1 is Ready. Pond 2 is Approaching, with two fish marked Needs action.

**Demo tips**
- *Photos:* every round screens each photo directly. Checked skin-erosion, red-sore and no-defect pairs are in `docs/demo-photos/`. A photo with a quality problem is still screened, with a note. Enter the scale weight and ruler length to see weight, length and K.

## Field use

```powershell
cd backend
py -3.12 -m venv .venv
.venv\Scripts\pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # set TILAPIERS_SECRET_KEY and TILAPIERS_OPERATOR_PASSWORD
cd ..\frontend; npm install; npx vite build; cd ..\backend
.venv\Scripts\python -m uvicorn tilapiers.main:app --host 0.0.0.0 --port 8000
```

On first start with an empty database, one operator account is created: `operator`, with the password from `TILAPIERS_OPERATOR_PASSWORD` (falling back to legacy `TILAPIERS_ADMIN_PASSWORD`, then `operator123`). **Change it right away.**

**Upgrading an existing database:** existing accounts keep their usernames and passwords (roles are retired; every account can do everything). Before the first upgrade, the server saves a copy of the database next to it in the data folder as `tilapiers.db.pre-migrate-<timestamp>`. Backups taken with older versions can still be restored in Settings; they are upgraded the same way.

## Development

```powershell
cd backend; .venv\Scripts\python -m pytest          # backend tests
cd frontend; npm run dev                             # http://localhost:5173, proxies /api to :8000
cd frontend; npm test; npm run lint; npm run typecheck; npm run build
cd frontend; npm run e2e                             # Playwright, mobile + desktop, with axe accessibility checks
```

See `docs/ARCHITECTURE.md` for how the pieces fit together. The design is in `docs/superpowers/specs/2026-10-28-tilapiers-final-design.md`.
