"""Reproducible CLI evaluation script for unseen local photos.

Evaluates the deployed health-screening model (`yolov8s_best.pt`) and/or the deployed batch
segmenter (`yolo11s_batch_seg.pt`) on a user-supplied folder of unseen photos using the exact
same vision and counting pipeline as the web application. Never fabricates metrics.

Usage:
    python backend/scripts/eval_unseen.py --screener PATH/TO/LABELED_DIR [--out report.json]
    python backend/scripts/eval_unseen.py --segmenter PATH/TO/GROUP_DIR [--counts counts.csv] [--out report.json]
"""

import argparse
import csv
import json
import math
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tilapiers.config import MODELS_DIR  # noqa: E402
from tilapiers.rules.health import EROSION, HEALTHY, RED_SORES  # noqa: E402
from tilapiers.rules.thresholds import Thresholds  # noqa: E402
from tilapiers.vision import counting, quality  # noqa: E402
from tilapiers.vision.screening import Screener  # noqa: E402
from tilapiers.vision.segmentation import PRE_CAP_MAX, Segmenter  # noqa: E402

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
CLASS_ALIASES = {
    "healthy": HEALTHY,
    "no visible defect": HEALTHY,
    "skin erosion": EROSION,
    "skin_erosion": EROSION,
    "tilv": EROSION,
    "red sores": RED_SORES,
    "red_sores": RED_SORES,
    "aeromonas": RED_SORES,
}
SCREEN_CLASSES = [HEALTHY, EROSION, RED_SORES]


def _iter_images(directory: Path):
    return sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)


def evaluate_screener(root: Path, screener, det_conf: float):
    """Evaluate top-1 photo classification on `root/<ClassName>/*.jpg` or raw unlabeled `root/*.jpg`."""
    if not screener.available:
        return {"error": screener.error, "n": 0, "predictions": []}

    subdirs = [d for d in sorted(root.iterdir()) if d.is_dir() and d.name.strip().lower() in CLASS_ALIASES]
    predictions = []
    if subdirs:
        labeled = True
        items = [(CLASS_ALIASES[d.name.strip().lower()], p) for d in subdirs for p in _iter_images(d)]
    else:
        labeled = False
        items = [(None, p) for p in _iter_images(root)]

    for truth, path in items:
        try:
            img = quality.load(path)
        except Exception as exc:
            predictions.append({"file": str(path.relative_to(root)), "truth": truth, "pred": None,
                                "conf": None, "error": str(exc)})
            continue
        dets = screener.predict(img, det_conf)
        disease = [d for d in dets if d["cls"] != HEALTHY]
        best = max(disease or dets, key=lambda d: d["conf"]) if dets else None
        predictions.append({
            "file": str(path.relative_to(root)),
            "truth": truth,
            "pred": best["cls"] if best else None,
            "conf": best["conf"] if best else None,
        })

    if not labeled:
        return {
            "mode": "screener",
            "model": screener.info(),
            "det_conf": det_conf,
            "n": len(predictions),
            "note": "no ground truth: metrics not computed",
            "predictions": predictions,
        }

    valid = [p for p in predictions if p.get("error") is None]
    n = len(valid)
    labels = list(SCREEN_CLASSES)
    matrix = {t: {p: 0 for p in labels + ["Unscreened"]} for t in labels}
    for row in valid:
        pred_key = row["pred"] if row["pred"] in labels else "Unscreened"
        matrix[row["truth"]][pred_key] += 1

    correct = sum(1 for row in valid if row["pred"] == row["truth"])
    per_class = {}
    for cls in labels:
        tp = matrix[cls][cls]
        fp = sum(matrix[other][cls] for other in labels if other != cls)
        fn = sum(matrix[cls][other] for other in labels + ["Unscreened"] if other != cls)
        prec = round(tp / (tp + fp), 4) if (tp + fp) else None
        rec = round(tp / (tp + fn), 4) if (tp + fn) else None
        f1 = round(2 * prec * rec / (prec + rec), 4) if (prec and rec) else (0.0 if prec == 0 or rec == 0 else None)
        per_class[cls] = {"tp": tp, "fp": fp, "fn": fn, "precision": prec, "recall": rec, "f1": f1}

    return {
        "mode": "screener",
        "model": screener.info(),
        "det_conf": det_conf,
        "n": n,
        "accuracy": round(correct / n, 4) if n else None,
        "per_class": per_class,
        "confusion_matrix": matrix,
        "predictions": predictions,
    }


def _load_counts_csv(path: Path):
    counts = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name = (row.get("filename") or "").strip()
            raw = (row.get("count") or "").strip()
            if name and raw:
                counts[name] = int(raw)
    return counts


def evaluate_segmenter(root: Path, segmenter, screener, seg_conf: float, det_conf: float, counts_csv: Path | None):
    """Evaluate batch counting on `root/*.jpg`, optionally against `counts.csv` (`filename,count`)."""
    if not segmenter.available:
        return {"error": segmenter.error, "n": 0, "predictions": []}

    truth_map = _load_counts_csv(counts_csv) if counts_csv and counts_csv.is_file() else None
    predictions = []
    for path in _iter_images(root):
        try:
            img = quality.load(path)
        except Exception as exc:
            predictions.append({"file": path.name, "system_count": None,
                                "hand_count": truth_map.get(path.name) if truth_map else None, "error": str(exc)})
            continue
        h, w = img.shape[:2]
        try:
            raw, _ = segmenter.predict(img, seg_conf, cap=PRE_CAP_MAX)
        except TypeError:
            raw, _ = segmenter.predict(img, seg_conf)
        whole_dets = screener.predict(img, det_conf) if (screener and screener.available) else []
        pp = counting.postprocess(raw, whole_dets, w, h)
        sys_count = len(pp["fish"])
        hand = truth_map.get(path.name) if truth_map else None
        predictions.append({
            "file": path.name,
            "system_count": sys_count,
            "hand_count": hand,
            "diff": (sys_count - hand) if hand is not None else None,
            "rescued": len(pp["rescued"]),
        })

    paired = [p for p in predictions if p.get("error") is None and p.get("hand_count") is not None]
    if not paired:
        return {
            "mode": "segmenter",
            "model": segmenter.info(),
            "seg_conf": seg_conf,
            "n": len(predictions),
            "note": "no ground truth: metrics not computed",
            "predictions": predictions,
        }

    diffs = [p["system_count"] - p["hand_count"] for p in paired]
    n = len(diffs)
    return {
        "mode": "segmenter",
        "model": segmenter.info(),
        "seg_conf": seg_conf,
        "n": n,
        "mae": round(sum(abs(d) for d in diffs) / n, 3),
        "rmse": round(math.sqrt(sum(d * d for d in diffs) / n), 3),
        "exact_match_rate": round(sum(1 for d in diffs if d == 0) / n, 4),
        "mean_bias": round(sum(diffs) / n, 3),
        "predictions": predictions,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate deployed Tilapiers models on unseen local photos.")
    parser.add_argument("--screener", type=Path, help="Folder of single-fish photos (or class subfolders)")
    parser.add_argument("--segmenter", type=Path, help="Folder of group photos to count")
    parser.add_argument("--counts", type=Path, help="Optional CSV with filename,count columns for --segmenter")
    parser.add_argument("--yolo-weights", type=Path, default=MODELS_DIR / "yolov8s_best.pt")
    parser.add_argument("--seg-weights", type=Path, default=MODELS_DIR / "yolo11s_batch_seg.pt")
    parser.add_argument("--det-conf", type=float, default=Thresholds().det_conf)
    parser.add_argument("--seg-conf", type=float, default=Thresholds().batch_seg_conf)
    parser.add_argument("--out", type=Path, help="Optional JSON file path to write the report")
    args = parser.parse_args(argv)

    if not args.screener and not args.segmenter:
        parser.error("Provide --screener DIR and/or --segmenter DIR.")

    report = {}
    screener = Screener(args.yolo_weights) if (args.screener or args.segmenter) else None
    if args.screener:
        if not args.screener.is_dir():
            parser.error(f"Screener directory not found: {args.screener}")
        report["screener"] = evaluate_screener(args.screener, screener, args.det_conf)
    if args.segmenter:
        if not args.segmenter.is_dir():
            parser.error(f"Segmenter directory not found: {args.segmenter}")
        segmenter = Segmenter(args.seg_weights)
        report["segmenter"] = evaluate_segmenter(args.segmenter, segmenter, screener,
                                                 args.seg_conf, args.det_conf, args.counts)

    text = json.dumps(report, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
