# Demo photos

Public Nile tilapia photos for verifying single-fish screening and Smart Capture auto-routing.
Start a sampling round (default `auto` mode) and upload Side A first — Tilapiers automatically routes
each single-fish photo to **Single fish** and prompts you to add **Side B (other side)**.

| Fish | Expected Smart Capture route | Expected screening | Expected Health status |
|---|---|---|---|
| fish1 (Side A & B) | Single fish (1 fish) | Skin erosion | Needs action |
| fish2 (Side A & B) | Single fish (1 fish) | Skin erosion | Needs action |
| fish3 (Side A & B) | Single fish (1 fish) | Red sores | Needs action |
| fish4 (Side A & B) | Single fish (1 fish) | Red sores | Needs action |
| fish5 (Side A & B) | Single fish (1 fish; body+tail merged) | Healthy | Normal |
| fish6 (Side A & B) | Single fish (1 fish) | Healthy | Normal |
| Group / multi-fish photo | Group photo (2+ fish) | Outlined, numbered & screened per fish | Round summary + hand-count diff |

Each single-fish photo was verified through the app's pipeline with `yolov8s_best.pt` and `yolo11s_batch_seg.pt`.

These photos come from a public dataset that may overlap the model's training data, so they show that the
system works, not how accurate it is. For unseen accuracy evaluation, use `backend/scripts/eval_unseen.py`
and the Evaluation page.

Source: "Tilapia Skin Disease" by inchang, Roboflow Universe,
https://universe.roboflow.com/inchang/tilapia-skin-disease-e3eov — licensed CC BY 4.0. Files renamed; not modified.
