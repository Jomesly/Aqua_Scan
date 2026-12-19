"""Rule-based image-quality check (paper Image-Quality Check, step 3).

Sharpness (variance of the Laplacian), exposure (mean brightness) and glare
(share of blown-out pixels) are measured from the photo. The thresholds are
starting values to be set on the pilot photos at the study site.
"""

import io
import warnings

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_SIDE = 1024
MAX_IMAGE_PIXELS = 50_000_000
MAX_RAW_LONG_SIDE = 4096
SHARPNESS_MIN = 60.0
BRIGHTNESS_MIN = 50.0
BRIGHTNESS_MAX = 215.0
GLARE_MAX_SHARE = 0.08


def load(path_or_bytes):
    """Read a photo as BGR, honoring EXIF orientation and guarding against decompression bombs."""
    if isinstance(path_or_bytes, (bytes, bytearray)):
        if not path_or_bytes:
            raise ValueError("Empty image")
        src = io.BytesIO(path_or_bytes)
    else:
        src = path_or_bytes

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(src) as opened:
            w, h = opened.size
            if w <= 0 or h <= 0 or w * h > MAX_IMAGE_PIXELS:
                raise ValueError("Image dimensions exceed safety limit")
            rgb = ImageOps.exif_transpose(opened).convert("RGB")

    bgr = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
    bh, bw = bgr.shape[:2]
    long_side = max(bh, bw)
    if long_side > MAX_RAW_LONG_SIDE:
        scale = MAX_RAW_LONG_SIDE / long_side
        bgr = cv2.resize(bgr, (max(1, round(bw * scale)), max(1, round(bh * scale))), interpolation=cv2.INTER_AREA)
    return bgr


def assess(img_bgr):
    h, w = img_bgr.shape[:2]
    scale = MAX_SIDE / max(h, w)
    small = cv2.resize(img_bgr, (int(w * scale), int(h * scale))) if scale < 1 else img_bgr
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    bright = float(gray.mean())
    glare = float(np.mean(np.all(small >= 250, axis=-1)))
    reasons = []
    if sharp < SHARPNESS_MIN:
        reasons.append("Photo is blurry: hold the phone steady on the stand and tap to focus on the fish.")
    if bright < BRIGHTNESS_MIN:
        reasons.append("Photo is too dark: move out of deep shade.")
    elif bright > BRIGHTNESS_MAX:
        reasons.append("Photo is too bright: shade the fish from direct sun.")
    if glare > GLARE_MAX_SHARE:
        reasons.append("Strong glare on the fish: tilt the phone or shade the fish to remove reflections.")
    return {"ok": not reasons, "sharpness": round(sharp, 1), "brightness": round(bright, 1),
            "glare_share": round(glare, 4), "reasons": reasons}
