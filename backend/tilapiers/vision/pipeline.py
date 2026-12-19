"""Per-photo, batch, and Smart Capture processing (paper Figures 4, 9 and 10).

quality check -> disease screening / segmentation -> annotated photo. There is no
sampling board: length and weight come from the manual ruler and scale fields, never
from the photo. Quality problems are reported as notes; the photo is still screened.
"""

import time

import cv2
import numpy as np

from ..rules.health import EROSION, HEALTHY, RED_SORES
from . import counting, quality

COLORS = {HEALTHY: (80, 160, 40), RED_SORES: (30, 30, 200), EROSION: (20, 120, 230)}


def _tag_size(text):
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
    return tw + 8, th + base + 4, th, base


def _tag_at(img, text, rx, ry, color):
    """Draw a solid tag with its top-left corner at (rx, ry)."""
    bw, bh, th, _base = _tag_size(text)
    cv2.rectangle(img, (rx, ry), (rx + bw, ry + bh), color, -1)
    cv2.putText(img, text, (rx + 4, ry + th + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)


def _tag(img, text, x, y, color):
    """Text on a solid tag just above (x, y), or just below it at the top edge, so it reads on any photo."""
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
    ty = y - 6 if y - th - base - 6 >= 0 else y + th + 8
    cv2.rectangle(img, (x, ty - th - 4), (x + tw + 8, ty + base), color, -1)
    cv2.putText(img, text, (x + 4, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)


def _dashed_rect(img, x1, y1, x2, y2, color, thickness=3, dash=12, gap=8):
    """Draw a dashed rectangle outline (used for screener-rescued fish in group photos)."""
    for edge in (((x1, y1), (x2, y1)), ((x2, y1), (x2, y2)), ((x2, y2), (x1, y2)), ((x1, y2), (x1, y1))):
        (ax, ay), (bx, by) = edge
        dist = float(np.hypot(bx - ax, by - ay))
        if dist <= 0:
            continue
        dx, dy = (bx - ax) / dist, (by - ay) / dist
        pos = 0.0
        while pos < dist:
            end = min(dist, pos + dash)
            p0 = (int(round(ax + dx * pos)), int(round(ay + dy * pos)))
            p1 = (int(round(ax + dx * end)), int(round(ay + dy * end)))
            cv2.line(img, p0, p1, color, thickness, cv2.LINE_AA)
            pos += dash + gap


def process_photo(img, t, screener, annotated_path, dets=None, q=None, screen_ms=None):
    t0 = time.perf_counter()
    q = q if q is not None else quality.assess(img)
    reasons = [f"Quality note: {r}" for r in q["reasons"]]

    if dets is not None:
        if not dets:
            reasons.append(f"No fish class above the detection threshold ({t.det_conf:.0%}): fish not screened.")
        s_ms = screen_ms if screen_ms is not None else 0.0
    elif not screener.available:
        dets = []
        s_ms = 0.0
        reasons.append("Screening model unavailable: fish not screened.")
    else:
        ts = time.perf_counter()
        dets = screener.predict(img, t.det_conf)
        s_ms = (time.perf_counter() - ts) * 1000.0
        if not dets:
            reasons.append(f"No fish class above the detection threshold ({t.det_conf:.0%}): fish not screened.")
    # A defect box wins over a whole-fish Healthy box in the same photo, as it does
    # across the two sides (paper Step 10): missing a defect is the costlier error.
    disease = [d for d in dets if d["cls"] != HEALTHY]
    best = max(disease or dets, key=lambda d: d["conf"]) if dets else None
    top = {"cls": best["cls"], "conf": best["conf"]} if best else None

    # Draw on a copy sized for the screen (long side 960-1280 px), so labels stay readable on small photos.
    long_side = max(img.shape[:2])
    s = 1280 / long_side if long_side > 1280 else 960 / long_side if long_side < 960 else 1.0
    vis = cv2.resize(img, (round(img.shape[1] * s), round(img.shape[0] * s)),
                     interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA) if s != 1 else img.copy()
    for d in sorted(dets, key=lambda d: d is best):
        x1, y1, x2, y2 = (int(v * s) for v in d["box"])
        color = COLORS.get(d["cls"], (200, 200, 200))
        cv2.rectangle(vis, (x1, y1), (x2, y2), color, 3 if d is best else 1)
        _tag(vis, f"{d['cls']} {d['conf']:.0%}", x1, y1, color)
    annotated = bool(cv2.imwrite(str(annotated_path), vis, [cv2.IMWRITE_JPEG_QUALITY, 85]))
    total_ms = (time.perf_counter() - t0) * 1000.0
    inference_ms = {"segment": 0.0, "screen": round(s_ms, 1), "total": round(max(total_ms, s_ms), 1)}

    return {"ok": True, "reasons": reasons, "quality": q, "board": None, "outline": None, "detections": dets,
            "top": top, "length_cm": None, "area_cm2": None, "annotated": annotated, "inference_ms": inference_ms}


def merge_sides(results):
    """Combine both photos of a fish (paper Figure 10, steps 6 and 10)."""
    good = [r for r in results if r and r.get("ok")]
    tops = [r["top"] for r in good if r.get("top")]
    disease = [x for x in tops if x["cls"] != HEALTHY]
    pick = max(disease or tops, key=lambda x: x["conf"]) if tops else None
    lengths = [r["length_cm"] for r in good if r.get("length_cm") is not None]
    areas = [r["area_cm2"] for r in good if r.get("area_cm2") is not None]
    return {"cls": pick["cls"] if pick else None, "conf": pick["conf"] if pick else None,
            "length_cm": round(sum(lengths) / len(lengths), 2) if lengths else None,
            "area_cm2": round(sum(areas) / len(areas), 2) if areas else None,
            "sides": len(good)}


# ------------------------------------------------------------------ batch photo mode
STATUS_HEALTHY, STATUS_FLAGGED, STATUS_NOT_SCREENED = "Healthy", "Flagged", "Not screened"
STATUS_COLORS = {STATUS_HEALTHY: (80, 160, 40), STATUS_FLAGGED: (30, 30, 200), STATUS_NOT_SCREENED: (150, 150, 150)}
BLUR_KSIZE = 31
MIN_CROP_PX = 16


def _reading_order(fish, img_h):
    """Top-to-bottom in six horizontal bands, then left to right."""
    band = max(1.0, img_h / 6)
    return sorted(fish, key=lambda f: ((f["box"][1] + f["box"][3]) / 2 // band, (f["box"][0] + f["box"][2]) / 2))


def _screen_crop(img, f, t, screener):
    """Blur everything outside this fish's mask, screen the crop. Returns (cls, conf)."""
    x, y, w, h = f["rect"]
    crop = img[y:y + h, x:x + w]
    focused = cv2.GaussianBlur(crop, (BLUR_KSIZE, BLUR_KSIZE), 0)
    inside = f["mask"] > 0
    focused[inside] = crop[inside]
    dets = screener.predict(focused, t.det_conf)
    disease = [d for d in dets if d["cls"] != HEALTHY]
    best = max(disease or dets, key=lambda d: d["conf"]) if dets else None
    return (best["cls"], best["conf"]) if best else (None, None)


def _predict_seg(segmenter, img, seg_conf):
    """Call segmenter.predict, requesting up to PRE_CAP_MAX when supported (preserving simple fake signatures)."""
    from .segmentation import PRE_CAP_MAX

    try:
        return segmenter.predict(img, seg_conf, cap=PRE_CAP_MAX)
    except TypeError:
        return segmenter.predict(img, seg_conf)


def process_batch_photo(img, t, segmenter, screener, annotated_path, seg_conf=0.65,
                        raw_fish=None, found=None, whole_dets=None, post=None, q=None, seg_ms=None):
    """Batch photo: count every tilapia (segmenter), screen each one on its own masked crop (screener).

    Quality problems are notes; nothing is rejected.
    """
    from .segmentation import MAX_BATCH_FISH

    t0 = time.perf_counter()
    h_img, w_img = img.shape[:2]
    q = q if q is not None else quality.assess(img)
    reasons = [f"Quality note: {r}" for r in q["reasons"]]
    fish = []
    rescued_count = 0
    segment_time_ms = seg_ms if seg_ms is not None else 0.0

    if post is not None:
        kept = list(post["fish"])
        found = len(kept) if found is None else found
        rescued_count = len(post.get("rescued", []))
        fish = kept[:MAX_BATCH_FISH]
    elif not segmenter.available:
        found = 0
        reasons.append("Batch model unavailable: fish not counted.")
    else:
        if raw_fish is None:
            ts = time.perf_counter()
            raw_fish, found = _predict_seg(segmenter, img, seg_conf)
            segment_time_ms = (time.perf_counter() - ts) * 1000.0
        elif found is None:
            found = len(raw_fish)
        pp = counting.postprocess(raw_fish, whole_dets or [], w_img, h_img)
        rescued_count = len(pp["rescued"])
        fish = pp["fish"][:MAX_BATCH_FISH]
        if not fish:
            reasons.append(f"No tilapia found above the batch threshold ({seg_conf:.0%}): "
                           "spread the fish out on a plain surface and retake.")

    if found and found > MAX_BATCH_FISH:
        reasons.append(f"Showing the {MAX_BATCH_FISH} clearest fish of {found} found.")
    if fish and not screener.available:
        reasons.append("Screening model unavailable: fish counted but not screened.")
    if rescued_count:
        reasons.append(f"{rescued_count} fish outline{'s' if rescued_count > 1 else ''} rescued using screening box "
                       "(shown with a dashed border).")

    out = []
    ts_screen = time.perf_counter()
    for i, f in enumerate(_reading_order(fish, h_img), start=1):
        bw, bh = f["box"][2] - f["box"][0], f["box"][3] - f["box"][1]
        cls = conf = None
        if screener.available and bw >= MIN_CROP_PX and bh >= MIN_CROP_PX:
            cls, conf = _screen_crop(img, f, t, screener)
        status = STATUS_NOT_SCREENED if cls is None else STATUS_HEALTHY if cls == HEALTHY else STATUS_FLAGGED
        out.append({**f, "index": i, "cls": cls, "conf": conf, "status": status})
    screen_time_ms = (time.perf_counter() - ts_screen) * 1000.0

    unscreened = sum(1 for f in out if f["status"] == STATUS_NOT_SCREENED)
    if screener.available and unscreened:
        reasons.append(f"{unscreened} fish not screened: no fish class above the detection threshold "
                       f"({t.det_conf:.0%}) or too small.")

    long_side = max(h_img, w_img)
    s = 1280 / long_side if long_side > 1280 else 960 / long_side if long_side < 960 else 1.0
    vis = cv2.resize(img, (round(w_img * s), round(h_img * s)),
                     interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA) if s != 1 else img.copy()
    vh, vw = vis.shape[:2]

    for f in out:
        color = STATUS_COLORS[f["status"]]
        if f.get("rescued"):
            x1, y1, x2, y2 = (int(round(v * s)) for v in f["box"])
            _dashed_rect(vis, x1, y1, x2, y2, color, thickness=3)
        else:
            contours, _ = cv2.findContours(f["mask"], cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            x, y = f["rect"][:2]
            scaled = [((c.reshape(-1, 2) + (x, y)) * s).astype(np.int32) for c in contours if len(c) >= 2]
            if scaled:
                cv2.polylines(vis, scaled, True, color, 3, cv2.LINE_AA)

    if out:  # place all tags last using non-overlapping layout so no outline or tag hides a number
        labels = [f"#{f['index']}" for f in out]
        scaled_boxes = [[v * s for v in f["box"]] for f in out]
        sizes = [_tag_size(lab)[:2] for lab in labels]
        coords = counting.place_tags(scaled_boxes, sizes, vw, vh)
        for f, lab, (rx, ry) in zip(out, labels, coords):
            _tag_at(vis, lab, rx, ry, STATUS_COLORS[f["status"]])

    annotated = bool(cv2.imwrite(str(annotated_path), vis, [cv2.IMWRITE_JPEG_QUALITY, 85]))
    total_ms = (time.perf_counter() - t0) * 1000.0
    inference_ms = {
        "segment": round(segment_time_ms, 1),
        "screen": round(screen_time_ms, 1),
        "total": round(max(total_ms, segment_time_ms + screen_time_ms), 1),
    }

    public = [{
        "index": f["index"],
        "box": [round(float(v), 1) for v in f["box"]],
        "seg_conf": round(float(f["seg_conf"]), 4),
        "cls": f["cls"],
        "conf": f["conf"],
        "status": f["status"],
        "rescued": bool(f.get("rescued", False)),
    } for f in out]
    return {"ok": True, "fish_count": len(public),
            "healthy_count": sum(1 for f in public if f["status"] == STATUS_HEALTHY),
            "flagged_count": sum(1 for f in public if f["status"] == STATUS_FLAGGED),
            "fish": public, "annotated": annotated, "reasons": reasons, "quality": q,
            "inference_ms": inference_ms}


# ------------------------------------------------------------------ Smart Capture (auto-detect)
NONE_TIPS = [
    "Hold the phone straight above the fish in even light.",
    "For one fish, fill most of the frame including the tail fin.",
    "For a group photo, lay fish side by side on a plain surface.",
]


def process_capture(img, t, segmenter, screener, annotated_path, seg_conf=0.65, force_mode="auto"):
    """Unified Smart Capture pipeline: auto-routes to none, single, or batch (or honors force_mode)."""
    t0 = time.perf_counter()
    h_img, w_img = img.shape[:2]
    q = quality.assess(img)
    forced = force_mode in ("single", "batch")

    if force_mode == "single":
        single_res = process_photo(img, t, screener, annotated_path, q=q)
        return {
            "detected_mode": "single",
            "forced": True,
            "inference_ms": single_res["inference_ms"],
            "quality": q,
            "reasons": single_res["reasons"],
            "tips": [],
            "single": single_res,
            "batch": None,
        }

    if force_mode == "batch":
        whole_dets = []
        s_ms = 0.0
        if screener.available:
            ts = time.perf_counter()
            whole_dets = screener.predict(img, t.det_conf)
            s_ms = (time.perf_counter() - ts) * 1000.0
        batch_res = process_batch_photo(img, t, segmenter, screener, annotated_path, seg_conf=seg_conf,
                                        whole_dets=whole_dets, q=q)
        if batch_res["fish_count"] == 0:
            tips = list(q["reasons"]) + list(NONE_TIPS)
            return {
                "detected_mode": "none",
                "forced": True,
                "inference_ms": {
                    "segment": batch_res["inference_ms"]["segment"],
                    "screen": round(batch_res["inference_ms"]["screen"] + s_ms, 1),
                    "total": round((time.perf_counter() - t0) * 1000.0, 1),
                },
                "quality": q,
                "reasons": batch_res["reasons"],
                "tips": tips,
                "single": None,
                "batch": None,
            }
        return {
            "detected_mode": "batch",
            "forced": True,
            "inference_ms": batch_res["inference_ms"],
            "quality": q,
            "reasons": batch_res["reasons"],
            "tips": [],
            "single": None,
            "batch": batch_res,
        }

    # Auto mode: run segmenter + whole-photo screener once and reuse both results
    raw_fish, found = [], 0
    seg_ms = 0.0
    if segmenter and segmenter.available:
        ts = time.perf_counter()
        raw_fish, found = _predict_seg(segmenter, img, seg_conf)
        seg_ms = (time.perf_counter() - ts) * 1000.0

    whole_dets = []
    screen_ms = 0.0
    if screener and screener.available:
        ts = time.perf_counter()
        whole_dets = screener.predict(img, t.det_conf)
        screen_ms = (time.perf_counter() - ts) * 1000.0

    post = counting.postprocess(raw_fish, whole_dets, w_img, h_img)
    mode = counting.route(
        post["fish"],
        whole_dets,
        img_w=w_img,
        img_h=h_img,
        segmenter_available=bool(segmenter and segmenter.available),
        screener_available=bool(screener and screener.available),
    )

    if mode == "none":
        reasons = [f"Quality note: {r}" for r in q["reasons"]]
        if not (segmenter and segmenter.available) and not (screener and screener.available):
            reasons.append("Screening and counting models are unavailable.")
        else:
            reasons.append("No tilapia detected in this photo. Retake with the fish clearly visible.")
        tips = list(q["reasons"]) + list(NONE_TIPS)
        total_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "detected_mode": "none",
            "forced": forced,
            "inference_ms": {"segment": round(seg_ms, 1), "screen": round(screen_ms, 1), "total": round(total_ms, 1)},
            "quality": q,
            "reasons": reasons,
            "tips": tips,
            "single": None,
            "batch": None,
        }

    if mode == "single":
        single_res = process_photo(img, t, screener, annotated_path, dets=whole_dets if (screener and screener.available) else None,
                                   q=q, screen_ms=screen_ms)
        total_ms = (time.perf_counter() - t0) * 1000.0
        single_res["inference_ms"] = {
            "segment": round(seg_ms, 1),
            "screen": round(screen_ms, 1),
            "total": round(max(total_ms, seg_ms + screen_ms), 1),
        }
        return {
            "detected_mode": "single",
            "forced": forced,
            "inference_ms": single_res["inference_ms"],
            "quality": q,
            "reasons": single_res["reasons"],
            "tips": [],
            "single": single_res,
            "batch": None,
        }

    # mode == "batch"
    batch_res = process_batch_photo(
        img, t, segmenter, screener, annotated_path,
        seg_conf=seg_conf, found=found, whole_dets=whole_dets, post=post, q=q, seg_ms=seg_ms,
    )
    total_ms = (time.perf_counter() - t0) * 1000.0
    batch_res["inference_ms"] = {
        "segment": round(seg_ms, 1),
        "screen": round(screen_ms + batch_res["inference_ms"]["screen"], 1),
        "total": round(max(total_ms, seg_ms + screen_ms + batch_res["inference_ms"]["screen"]), 1),
    }
    return {
        "detected_mode": "batch",
        "forced": forced,
        "inference_ms": batch_res["inference_ms"],
        "quality": q,
        "reasons": batch_res["reasons"],
        "tips": [],
        "single": None,
        "batch": batch_res,
    }
