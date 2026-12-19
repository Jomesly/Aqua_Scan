import numpy as np


class FakeScreener:
    """Test double for the YOLO screener: returns one fixed detection."""

    available = True
    name = "fake"
    error = None
    names = {0: "Healthy", 1: "Aeromonas", 2: "TiLV"}

    def __init__(self, cls="Healthy", conf=0.9, box=None):
        self.cls, self.conf, self.box = cls, conf, box

    def predict(self, img, conf):
        h, w = img.shape[:2]
        return [{"cls": self.cls, "conf": self.conf, "box": self.box or [0, 0, w, h]}] if self.conf >= conf else []

    def info(self):
        return {"name": self.name, "available": True, "error": None, "classes": list(self.names.values())}


class FakeSegmenter:
    """Return configured masks that meet the supplied model cutoff."""

    available = True

    def __init__(self, fish=(), found=None):
        self.fish = list(fish)
        self.found = found

    def predict(self, _img, conf):
        fish = [f for f in self.fish if f["seg_conf"] >= conf]
        return fish, len(fish) if self.found is None else self.found

    def info(self):
        return {"name": "fake segmenter", "available": True, "error": None}


def detected_fish(x, y, width=24, height=24, score=0.95):
    return {
        "box": [x, y, x + width, y + height],
        "seg_conf": score,
        "rect": (x, y, width, height),
        "mask": np.full((height, width), 255, dtype=np.uint8),
    }
