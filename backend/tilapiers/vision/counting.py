"""Pure post-processing, smart single-vs-batch routing, and non-overlapping tag layout.

Operates on plain detection dicts and optional crop-sized uint8 masks, with no YOLO dependency,
so every stage is fast and directly unit-testable.
"""

import math

import numpy as np

# Deduplication thresholds
DEDUPE_MASK_IOU = 0.50
DEDUPE_MASK_CONTAIN = 0.70
DEDUPE_BOX_OV = 0.85

# Fragment suppression thresholds (box area only; mask coverage is never used so sparse real masks survive)
MIN_SPECK_FRAC = 0.004
MIN_REL_FRAC = 0.025
REL_LARGEST_RATIO = 0.20
REL_CONF_GUARD = 0.90

# Corner / hand edge-clutter guard (applied in auto-routing)
EDGE_CLUTTER_MAX_FRAC = 0.10
EDGE_MARGIN_FRAC = 0.005

# Whole-fish body+tail merge (fixes single fish split into two masks inside one whole-fish screener box)
MERGE_SCREENER_MIN_FRAC = 0.25
MERGE_SCREENER_MIN_CONF = 0.50
MERGE_CHILD_OV = 0.80

# Screener-assisted rescue (only in multi-fish photos with >= 2 kept fish; never promotes 1-fish to batch)
RESCUE_SCREENER_MIN_CONF = 0.50
RESCUE_KEPT_MAX_OV = 0.20
RESCUE_FRAG_MIN_OV = 0.60


def box_area(box):
    return max(0.0, float(box[2]) - float(box[0])) * max(0.0, float(box[3]) - float(box[1]))


def box_intersection(a, b):
    x0 = max(float(a[0]), float(b[0]))
    y0 = max(float(a[1]), float(b[1]))
    x1 = min(float(a[2]), float(b[2]))
    y1 = min(float(a[3]), float(b[3]))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0)


def box_ov(a, b):
    """Intersection area divided by the area of the smaller box."""
    denom = min(box_area(a), box_area(b))
    if denom <= 0.0:
        return 0.0
    return box_intersection(a, b) / denom


def box_frac(box, img_w, img_h):
    img_area = float(img_w) * float(img_h)
    return box_area(box) / img_area if img_area > 0 else 0.0


def edges_touched(box, img_w, img_h, margin_frac=EDGE_MARGIN_FRAC):
    """Number of image borders the box touches within `margin_frac` of image dimensions."""
    mx = float(img_w) * margin_frac
    my = float(img_h) * margin_frac
    count = 0
    if float(box[0]) <= mx:
        count += 1
    if float(box[1]) <= my:
        count += 1
    if float(box[2]) >= float(img_w) - mx:
        count += 1
    if float(box[3]) >= float(img_h) - my:
        count += 1
    return count


def _crop_rect(box, img_w, img_h, pad=0.06):
    bw, bh = float(box[2]) - float(box[0]), float(box[3]) - float(box[1])
    x0 = math.floor(max(0.0, float(box[0]) - pad * bw))
    y0 = math.floor(max(0.0, float(box[1]) - pad * bh))
    x1 = math.ceil(min(float(img_w), float(box[2]) + pad * bw))
    y1 = math.ceil(min(float(img_h), float(box[3]) + pad * bh))
    return x0, y0, max(0, x1 - x0), max(0, y1 - y0)


def _rect_mask(box, rect):
    x0, y0, w, h = rect
    mask = np.zeros((h, w), dtype=np.uint8)
    bx0, by0 = max(0, math.floor(box[0]) - x0), max(0, math.floor(box[1]) - y0)
    bx1, by1 = min(w, math.ceil(box[2]) - x0), min(h, math.ceil(box[3]) - y0)
    if bx1 > bx0 and by1 > by0:
        mask[by0:by1, bx0:bx1] = 255
    return mask


def _mask_overlap(a, b):
    """(iou, containment) between two fish masks inside the union of their crop rects, never full image size."""
    ma, mb = a.get("mask"), b.get("mask")
    ra, rb = a.get("rect"), b.get("rect")
    if ma is None or mb is None or ra is None or rb is None:
        return 0.0, 0.0
    ax, ay, aw, ah = ra
    bx, by, bw, bh = rb
    area_a = int(np.count_nonzero(ma))
    area_b = int(np.count_nonzero(mb))
    if area_a == 0 or area_b == 0:
        return 0.0, 0.0
    ix0 = max(ax, bx)
    iy0 = max(ay, by)
    ix1 = min(ax + aw, bx + bw)
    iy1 = min(ay + ah, by + bh)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0, 0.0
    sa = ma[iy0 - ay:iy1 - ay, ix0 - ax:ix1 - ax] > 0
    sb = mb[iy0 - by:iy1 - by, ix0 - bx:ix1 - bx] > 0
    inter = int(np.count_nonzero(sa & sb))
    if inter == 0:
        return 0.0, 0.0
    union = area_a + area_b - inter
    iou = inter / union if union > 0 else 0.0
    containment = inter / min(area_a, area_b)
    return iou, containment


def _enrich(f, img_w, img_h):
    """Ensure `box_frac` and `edges_touched` are populated without mutating the caller's dict."""
    out = dict(f)
    if "box_frac" not in out:
        out["box_frac"] = box_frac(out["box"], img_w, img_h)
    if "edges_touched" not in out:
        out["edges_touched"] = edges_touched(out["box"], img_w, img_h)
    return out


def dedupe(fish):
    """Drop duplicate overlapping detections, keeping the highest-confidence fish first."""
    ordered = sorted(fish, key=lambda f: float(f.get("seg_conf", 0.0)), reverse=True)
    kept = []
    dropped = []
    for cand in ordered:
        is_dup = False
        for k in kept:
            if box_ov(cand["box"], k["box"]) >= DEDUPE_BOX_OV:
                is_dup = True
                break
            if box_intersection(cand["box"], k["box"]) > 0.0:
                iou, contain = _mask_overlap(cand, k)
                if iou >= DEDUPE_MASK_IOU or contain >= DEDUPE_MASK_CONTAIN:
                    is_dup = True
                    break
        if is_dup:
            dropped.append({**cand, "suppress_reason": "duplicate"})
        else:
            kept.append(cand)
    return kept, dropped


def suppress_fragments(fish, img_w, img_h, drop_edge_clutter=False):
    """Drop specks (F1), small low-confidence fragments (F2), and optionally corner clutter (F3).

    Uses box area only (never mask coverage), protecting real fish with sparse polygon masks.
    """
    enriched = [_enrich(f, img_w, img_h) for f in fish]
    if not enriched:
        return [], []
    largest = max(f["box_frac"] for f in enriched)
    rel_cut = max(MIN_REL_FRAC, REL_LARGEST_RATIO * largest)
    kept = []
    suppressed = []
    for f in enriched:
        bf = float(f["box_frac"])
        conf = float(f.get("seg_conf", 0.0))
        et = int(f["edges_touched"])
        if bf < MIN_SPECK_FRAC:
            suppressed.append({**f, "suppress_reason": "speck"})
        elif bf < rel_cut and conf < REL_CONF_GUARD:
            suppressed.append({**f, "suppress_reason": "fragment"})
        elif drop_edge_clutter and et >= 2 and bf < EDGE_CLUTTER_MAX_FRAC:
            suppressed.append({**f, "suppress_reason": "edge_clutter"})
        else:
            kept.append(f)
    return kept, suppressed


def _merge_fish_group(group, img_w, img_h):
    """Combine split masks (e.g., body + tail of one close-up fish) into a single detection."""
    x0 = min(float(f["box"][0]) for f in group)
    y0 = min(float(f["box"][1]) for f in group)
    x1 = max(float(f["box"][2]) for f in group)
    y1 = max(float(f["box"][3]) for f in group)
    union_box = [x0, y0, x1, y1]
    rect = _crop_rect(union_box, img_w, img_h)
    rx, ry, rw, rh = rect
    has_masks = any(f.get("mask") is not None and f.get("rect") is not None for f in group)
    merged_mask = None
    if has_masks and rw > 0 and rh > 0:
        merged_mask = np.zeros((rh, rw), dtype=np.uint8)
        for f in group:
            m, r = f.get("mask"), f.get("rect")
            if m is None or r is None:
                continue
            fx, fy, fw, fh = r
            ix0 = max(rx, fx)
            iy0 = max(ry, fy)
            ix1 = min(rx + rw, fx + fw)
            iy1 = min(ry + rh, fy + fh)
            if ix1 > ix0 and iy1 > iy0:
                dst = merged_mask[iy0 - ry:iy1 - ry, ix0 - rx:ix1 - rx]
                src = m[iy0 - fy:iy1 - fy, ix0 - fx:ix1 - fx]
                merged_mask[iy0 - ry:iy1 - ry, ix0 - rx:ix1 - rx] = np.maximum(dst, src)
    img_area = float(img_w) * float(img_h)
    mask_frac = float(np.count_nonzero(merged_mask)) / img_area if merged_mask is not None and img_area > 0 else 0.0
    out = {
        "box": union_box,
        "seg_conf": max(float(f.get("seg_conf", 0.0)) for f in group),
        "box_frac": box_frac(union_box, img_w, img_h),
        "mask_frac": mask_frac,
        "edges_touched": edges_touched(union_box, img_w, img_h),
        "merged_count": len(group),
    }
    if merged_mask is not None:
        out["rect"] = rect
        out["mask"] = merged_mask
    return out


def merge_into_whole_fish(fish, screener_dets, img_w, img_h):
    """Merge 2+ seg masks that all sit inside a single large, confident whole-fish screener box."""
    current = [_enrich(f, img_w, img_h) for f in fish]
    if len(current) < 2 or not screener_dets:
        return current
    for det in sorted(screener_dets, key=lambda d: float(d.get("conf", 0.0)), reverse=True):
        if float(det.get("conf", 0.0)) < MERGE_SCREENER_MIN_CONF:
            continue
        if box_frac(det["box"], img_w, img_h) < MERGE_SCREENER_MIN_FRAC:
            continue
        inside_idx = [i for i, f in enumerate(current) if box_ov(f["box"], det["box"]) >= MERGE_CHILD_OV]
        if len(inside_idx) >= 2:
            group = [current[i] for i in inside_idx]
            merged = _merge_fish_group(group, img_w, img_h)
            first_idx = inside_idx[0]
            inside_set = set(inside_idx)
            next_list = []
            for i, f in enumerate(current):
                if i == first_idx:
                    next_list.append(merged)
                elif i not in inside_set:
                    next_list.append(f)
            current = next_list
    return current


def rescue_from_screener(kept, suppressed, screener_dets, img_w, img_h):
    """Rescue a real fish whose segmentation was only a suppressed fragment.

    Safeguard: never runs when `len(kept) < 2`, so rescue can never promote a 0-fish or 1-fish
    photo into a 2-fish batch. Both models must agree (confident disjoint screener box + F2/F3 fragment).
    """
    kept_all = [_enrich(f, img_w, img_h) for f in kept]
    if len(kept_all) < 2 or not suppressed or not screener_dets:
        return kept_all, []
    eligible = [(i, s) for i, s in enumerate(suppressed) if s.get("suppress_reason") in ("fragment", "edge_clutter")]
    if not eligible:
        return kept_all, []
    used = set()
    rescued = []
    for det in sorted(screener_dets, key=lambda d: float(d.get("conf", 0.0)), reverse=True):
        if float(det.get("conf", 0.0)) < RESCUE_SCREENER_MIN_CONF:
            continue
        dbox = [
            min(max(float(det["box"][0]), 0.0), float(img_w)),
            min(max(float(det["box"][1]), 0.0), float(img_h)),
            min(max(float(det["box"][2]), 0.0), float(img_w)),
            min(max(float(det["box"][3]), 0.0), float(img_h)),
        ]
        if any(box_ov(dbox, k["box"]) >= RESCUE_KEPT_MAX_OV for k in kept_all):
            continue
        match = next(
            ((i, s) for i, s in eligible if i not in used and box_ov(s["box"], dbox) >= RESCUE_FRAG_MIN_OV),
            None,
        )
        if not match:
            continue
        idx, frag = match
        used.add(idx)
        rect = _crop_rect(dbox, img_w, img_h)
        mask = _rect_mask(dbox, rect)
        bf = box_frac(dbox, img_w, img_h)
        item = {
            "box": dbox,
            "seg_conf": float(frag.get("seg_conf", 0.0)),
            "rect": rect,
            "mask": mask,
            "box_frac": bf,
            "mask_frac": bf,
            "edges_touched": edges_touched(dbox, img_w, img_h),
            "rescued": True,
        }
        kept_all.append(item)
        rescued.append(item)
    return kept_all, rescued


def postprocess(raw_fish, screener_dets, img_w, img_h, drop_edge_clutter=False):
    """Run deduplication, fragment suppression, body+tail merge, and multi-fish screener rescue."""
    deduped, dupes = dedupe(raw_fish)
    kept, suppressed = suppress_fragments(deduped, img_w, img_h, drop_edge_clutter=drop_edge_clutter)
    merged = merge_into_whole_fish(kept, screener_dets or [], img_w, img_h)
    final_fish, rescued = rescue_from_screener(merged, suppressed, screener_dets or [], img_w, img_h)
    return {
        "fish": final_fish,
        "dropped_dupes": dupes,
        "suppressed": suppressed,
        "rescued": rescued,
    }


def route(kept_fish, screener_dets, img_w=None, img_h=None, segmenter_available=True, screener_available=True):
    """Decide 'none', 'single', or 'batch' from post-processed seg fish and whole-photo screener hits.

    Small corner/edge-clutter boxes (touching >= 2 photo borders and < 10% of the frame) are excluded
    from the batch-threshold vote so hands/corners in close-up single-fish photos never trigger batch mode.
    """
    if not segmenter_available:
        return "single" if (screener_available and screener_dets) else "none"
    routing_fish = []
    for f in kept_fish:
        bf = f["box_frac"] if "box_frac" in f else (box_frac(f["box"], img_w, img_h) if img_w and img_h else 1.0)
        et = f["edges_touched"] if "edges_touched" in f else (
            edges_touched(f["box"], img_w, img_h) if img_w and img_h else 0
        )
        if et >= 2 and bf < EDGE_CLUTTER_MAX_FRAC:
            continue
        routing_fish.append(f)
    n = len(routing_fish)
    if n >= 2:
        return "batch"
    if n == 1:
        return "single"
    if screener_available and screener_dets:
        return "single"
    return "none"


def _rects_overlap(a, b, pad=2):
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return ax0 - pad < bx1 and bx0 - pad < ax1 and ay0 - pad < by1 and by0 - pad < ay1


def place_tags(boxes, tag_sizes, img_w, img_h, pad=2):
    """Pure non-overlapping label layout for `#1..#N` tags on crowded group photos.

    Returns a list of `(x, y)` top-left corners for each tag box in reading order.
    """
    placed = []
    out = []
    for box, (tw, th) in zip(boxes, tag_sizes):
        x1, y1, x2, y2 = (float(v) for v in box)
        tw, th = int(tw), int(th)
        candidates = [
            (int(round(x1)), int(round(y1)) - th - 2),                   # 1. above-left
            (int(round(x1)) + 4, int(round(y1)) + 4),                    # 2. inside top-left
            (int(round(x1)), int(round(y2)) + 2),                        # 3. below-left
            (int(round(x2)) - tw, int(round(y1)) - th - 2),              # 4. above-right
            (int(round((x1 + x2 - tw) / 2)), int(round((y1 + y2 - th) / 2))),  # 5. centre
        ]
        chosen = None
        for cx, cy in candidates:
            if cx < 0 or cy < 0 or cx + tw > img_w or cy + th > img_h:
                continue
            rect = (cx, cy, cx + tw, cy + th)
            if not any(_rects_overlap(rect, p, pad=pad) for p in placed):
                chosen = rect
                break
        if chosen is None:
            # Clamp the anchor candidate and nudge below overlapping tags until clear or at bottom border.
            cx = max(0, min(int(round(x1)), max(0, img_w - tw)))
            cy = max(0, min(int(round(y1)) + 4, max(0, img_h - th)))
            rect = (cx, cy, cx + tw, cy + th)
            for _ in range(len(placed) + 1):
                hits = [p for p in placed if _rects_overlap(rect, p, pad=pad)]
                if not hits:
                    break
                next_y = max(p[3] for p in hits) + pad + 1
                if next_y + th > img_h:
                    break
                rect = (cx, next_y, cx + tw, next_y + th)
            chosen = rect
        placed.append(chosen)
        out.append((chosen[0], chosen[1]))
    return out
