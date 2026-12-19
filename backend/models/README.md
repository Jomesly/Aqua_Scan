# Models

Two trained Ultralytics models are bundled in `backend/models/` so a fresh clone runs end-to-end:

1. **`yolov8s_best.pt` — Single-Fish Health Screening (22,527,530 bytes)**
   - SHA-256: `b802790135a8eb70ebcbdd146de6b1493855a90bf670845da7912e6ddc8f2c42`
   - Architecture: Ultralytics YOLOv8s object detector (100 epochs, 640 px, batch 16, seed 0, Colab T4).
   - Dataset provenance: trained/validated on the team's single-fish health screening corpus (**1,523 single-fish photos**).
   - Training labels: `0 Healthy`, `1 Aeromonas`, `2 TiLV`. Translated once in `tilapiers/vision/screening.py` (`DEFECT_OF_LABEL`) to visible defect flags: *Healthy*, *Skin erosion* (`TiLV`), and *Red sores* (`Aeromonas`).
   - Override via `TILAPIERS_YOLO_WEIGHTS` in `backend/.env`.

2. **`yolo11s_batch_seg.pt` — Batch Identification & Fish Counting v2 (20,489,764 bytes)**
   - SHA-256: `b6cd9b10cfc168897d8be219ee10b89156ee54d79358f0b3818debfe0bd47d83`
   - Architecture: Ultralytics YOLO11s-seg v2 instance segmentation model trained with sharp backgrounds (`retina_masks=True`, 640 px inference, default confidence **0.45**, NMS IoU **0.55**).
   - Class: 1 class (`tilapia`). Batch/group mode identifies and counts tilapia only (no per-fish lesion screening on group photos; visual lesion screening stays in single-fish mode).
   - Dataset provenance: trained on the team's group/batch corpus (**2,786 group photos**, polygon outline labeling & QA).
   - Held-out v2 test metrics (466 frames / 5,594 fish): `mAP50 = 0.9875`, `mAP50-95 = 0.9198`, `Precision = 97.41%`, `Recall = 98.95%`, `F1 = 98.1%`.
   - Used in Smart Capture (auto-routing between single-fish and group photos) and batch counting/outlining (`tilapiers/vision/segmentation.py`).
   - Override via `TILAPIERS_SEG_WEIGHTS` in `backend/.env`.

3. **`benchmarks/`**
   - Training run `results.csv`, `args.yaml`, curves, and confusion matrices for `yolov8s_best.pt`, read by the Evaluation page.
   - To evaluate either deployed model on unseen local photos without fabricating numbers, run `backend/scripts/eval_unseen.py`.
