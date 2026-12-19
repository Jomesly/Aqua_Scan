# Models

Two trained Ultralytics models are bundled in `backend/models/` so a fresh clone runs end-to-end:

1. **`yolov8s_best.pt` — Single-Fish Health Screening (~22 MB)**
   - Architecture: Ultralytics YOLOv8s object detector (100 epochs, 640 px, batch 16, seed 0, Colab T4).
   - Dataset provenance: trained/validated on the team's single-fish health screening corpus (**1,523 single-fish photos**).
   - Training labels: `0 Healthy`, `1 Aeromonas`, `2 TiLV`. Translated once in `tilapiers/vision/screening.py` (`DEFECT_OF_LABEL`) to visible defect flags: *Healthy*, *Skin erosion* (`TiLV`), and *Red sores* (`Aeromonas`).
   - Override via `TILAPIERS_YOLO_WEIGHTS` in `backend/.env`.

2. **`yolo11s_batch_seg.pt` — Batch Identification & Fish Counting (~20.5 MB)**
   - Architecture: Ultralytics YOLO11s-seg instance segmentation model (`retina_masks=True`, 640 px inference).
   - Class: 1 class (`tilapia`).
   - Dataset provenance: trained on the team's group/batch corpus (**2,786 group photos**, polygon outline labeling & QA).
   - Used in Smart Capture (auto-routing between single-fish and group photos) and batch counting/outlining.
   - Override via `TILAPIERS_SEG_WEIGHTS` in `backend/.env`.

3. **`benchmarks/`**
   - Training run `results.csv`, `args.yaml`, curves, and confusion matrices for `yolov8s_best.pt`, read by the Evaluation page.
   - To evaluate either deployed model on unseen local photos without fabricating numbers, run `backend/scripts/eval_unseen.py`.
