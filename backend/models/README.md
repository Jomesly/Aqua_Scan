# Models

- `yolov8s_best.pt` — screening detector trained by the study team
  (Ultralytics YOLOv8s, 100 epochs, 640 px, batch 16, seed 0, Colab T4), 22 MB.
  Training labels: `0 Healthy`, `1 Aeromonas`, `2 TiLV`. The app shows them as visible defects,
  not diseases: Healthy stays *Healthy*, TiLV → *Skin erosion*, Aeromonas → *Red sores*
  (`DEFECT_OF_LABEL` in `tilapiers/vision/screening.py`).
- `yolo11s_batch_seg.pt` — batch photo segmenter v2 (YOLO11s-seg, one class: tilapia, trained with sharp
  backgrounds), 20,489,764 bytes, SHA-256 `b6cd9b10cfc168897d8be219ee10b89156ee54d79358f0b3818debfe0bd47d83`.
  Batch mode identifies and counts tilapia only, at confidence 0.45 and NMS IoU 0.55
  (`tilapiers/vision/segmentation.py`).
- `benchmarks/` — the training run's `results.csv`, `args.yaml`, curves and confusion
  matrices. The Evaluation page reads them.

To use YOLO26s instead, set `TILAPIERS_YOLO_WEIGHTS` in `backend/.env`.
A segmentation model for the fish outline goes in `TILAPIERS_SEG_WEIGHTS`.
