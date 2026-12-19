"""Batch fish segmenter (YOLO11s-seg, one class: tilapia) for batch photo and Smart Capture modes.

Stage 1 of `pipeline.process_batch_photo()` and `pipeline.process_capture()`. Masks come back as
polygons and are drawn at crop size, so a high-resolution photo never holds full-size masks in memory.
"""

import logging
import math
import threading
from pathlib import Path

import cv2
import numpy as np

from .counting import box_frac, edges_touched

log = logging.getLogger(__name__)

SEG_CONF = 0.45
NMS_IOU = 0.55
MAX_BATCH_FISH = 50
PRE_CAP_MAX = 300
MAX_SEG_LONG_SIDE = 1280
CROP_PAD = 0.06
IMGSZ = 640


def crop_rect(box, img_w, img_h, pad=CROP_PAD):
    """Box padded by `pad` of its width/height on each side, clamped to the photo: (x, y, w, h)."""
    bw, bh = box[2] - box[0], box[3] - box[1]
    x0 = math.floor(max(0.0, box[0] - pad * bw))
    y0 = math.floor(max(0.0, box[1] - pad * bh))
    x1 = math.ceil(min(float(img_w), box[2] + pad * bw))
    y1 = math.ceil(min(float(img_h), box[3] + pad * bh))
    return x0, y0, max(0, x1 - x0), max(0, y1 - y0)


def polygon_crop_mask(polygon, rect, box):
    """Fill a photo-coordinate polygon into a crop-sized uint8 mask (0/255), cut to the unpadded box."""
    x0, y0, w, h = rect
    mask = np.zeros((h, w), dtype=np.uint8)
    if polygon is None or len(polygon) < 3:
        return mask
    pts = np.round(np.asarray(polygon, dtype=np.float64) - (x0, y0)).astype(np.int32)
    cv2.fillPoly(mask, [pts], 255)
    keep = np.zeros_like(mask)
    bx0, by0 = max(0, math.floor(box[0]) - x0), max(0, math.floor(box[1]) - y0)
    bx1, by1 = min(w, math.ceil(box[2]) - x0), min(h, math.ceil(box[3]) - y0)
    keep[by0:by1, bx0:bx1] = 255
    return cv2.bitwise_and(mask, keep)


class Segmenter:
    def __init__(self, weights_path):
        self.path = Path(weights_path) if weights_path else None
        self.name = self.path.stem if self.path else "none"
        self.available = False
        self.error = None
        self._model = None
        self._lock = threading.Lock()
        if not self.path or not self.path.exists():
            self.error = f"Weights not found: {self.path}"
            return
        try:
            from ultralytics import YOLO

            self._model = YOLO(str(self.path))
            if self._model.task != "segment" or list(dict(self._model.names).values()) != ["tilapia"]:
                self.error = f"Expected a 1-class tilapia segment model, got {self._model.task} {self._model.names}"
                return
            self.available = True
        except Exception as exc:  # pragma: no cover - depends on the local install
            log.exception("Could not load batch segmentation model")
            self.error = f"Could not load model: {exc}"

    def predict(self, img_bgr, conf=SEG_CONF, cap=MAX_BATCH_FISH):
        """Every tilapia in the photo, highest confidence first, bounded by `cap`.

        Downscales oversized inputs to <= 1280 px long side before running `retina_masks=True` so
        mask tensors stay memory-bounded, then rescales boxes and polygons back to photo pixels.
        Returns (fish, found).
        """
        if not self.available:
            return [], 0
        h, w = img_bgr.shape[:2]
        long_side = max(h, w)
        if long_side > MAX_SEG_LONG_SIDE:
            scale = MAX_SEG_LONG_SIDE / long_side
            work = cv2.resize(img_bgr, (max(1, round(w * scale)), max(1, round(h * scale))),
                              interpolation=cv2.INTER_AREA)
            inv_x = w / work.shape[1]
            inv_y = h / work.shape[0]
        else:
            work = img_bgr
            inv_x = inv_y = 1.0

        with self._lock:  # Ultralytics models are not thread-safe
            res = self._model.predict(
                work,
                conf=conf,
                iou=NMS_IOU,
                max_det=PRE_CAP_MAX,
                imgsz=IMGSZ,
                retina_masks=True,
                verbose=False,
            )[0]
        if res.boxes is None or res.masks is None:
            del res
            return [], 0
        raw_boxes = res.boxes.xyxy.cpu().numpy().tolist()
        confs = res.boxes.conf.cpu().numpy().tolist()
        polygons = [np.asarray(p, dtype=np.float64) for p in res.masks.xy]
        del res  # release full-resolution retina mask tensors immediately

        found = len(raw_boxes)
        img_area = float(w) * float(h)
        fish = []
        limit = cap if cap is not None else PRE_CAP_MAX
        for box, score, poly in list(zip(raw_boxes, confs, polygons))[:limit]:
            sx0 = min(max(box[0] * inv_x, 0.0), float(w))
            sy0 = min(max(box[1] * inv_y, 0.0), float(h))
            sx1 = min(max(box[2] * inv_x, 0.0), float(w))
            sy1 = min(max(box[3] * inv_y, 0.0), float(h))
            scaled_box = [sx0, sy0, sx1, sy1]
            rect = crop_rect(scaled_box, w, h)
            if not rect[2] or not rect[3]:
                continue
            if len(poly) >= 3 and (inv_x != 1.0 or inv_y != 1.0):
                poly = poly * np.array([inv_x, inv_y], dtype=np.float64)
            mask = polygon_crop_mask(poly, rect, scaled_box)
            if not mask.any():
                continue
            mask_frac = float(np.count_nonzero(mask)) / img_area if img_area > 0 else 0.0
            fish.append({
                "box": scaled_box,
                "seg_conf": float(score),
                "rect": rect,
                "mask": mask,
                "box_frac": box_frac(scaled_box, w, h),
                "mask_frac": mask_frac,
                "edges_touched": edges_touched(scaled_box, w, h),
            })
        return fish, found

    def info(self):
        return {
            "name": self.name,
            "available": self.available,
            "error": self.error,
            "path": str(self.path) if self.path else None,
        }
