from dataclasses import replace
from pathlib import Path

import cv2
import pytest
from fakes import FakeScreener
from synth import fish_photo

from tilapiers.config import MODELS_DIR
from tilapiers.rules.thresholds import Thresholds
from tilapiers.vision import pipeline, quality
from tilapiers.vision.screening import Screener

T = Thresholds()


def _side(cls, conf, L=None, A=None):
    return {"ok": True, "top": {"cls": cls, "conf": conf} if cls else None, "length_cm": L, "area_cm2": A}


def test_merge_disease_on_one_side_wins():
    m = pipeline.merge_sides([_side("Healthy", 0.9, 20, 90), _side("Skin erosion", 0.6, 22, 94)])
    assert (m["cls"], m["conf"]) == ("Skin erosion", 0.6)
    assert m["length_cm"] == 21 and m["area_cm2"] == 92 and m["sides"] == 2


def test_merge_two_healthy_takes_max_confidence():
    m = pipeline.merge_sides([_side("Healthy", 0.7), _side("Healthy", 0.9)])
    assert (m["cls"], m["conf"]) == ("Healthy", 0.9)


def test_merge_single_side():
    m = pipeline.merge_sides([_side("Healthy", 0.8, 20, 90)])
    assert m["sides"] == 1 and m["length_cm"] == 20


def test_merge_ignores_failed_photos():
    bad = {"ok": False, "top": {"cls": "Skin erosion", "conf": 0.99}, "length_cm": 50, "area_cm2": 1}
    m = pipeline.merge_sides([bad, _side("Healthy", 0.8, 20, 90)])
    assert m["cls"] == "Healthy" and m["sides"] == 1


def test_marker_free_photo_is_screened_and_annotated(tmp_path):
    annotated = tmp_path / "screened.jpg"
    result = pipeline.process_photo(fish_photo(), T, FakeScreener("Red sores", 0.7), annotated)
    assert result["ok"], result["reasons"]
    assert result["top"] == {"cls": "Red sores", "conf": 0.7}
    assert result["annotated"] and cv2.imread(str(annotated)) is not None
    assert not any("board" in reason.lower() for reason in result["reasons"])
    for key in ("board", "outline", "length_cm", "area_cm2"):
        assert result[key] is None


def test_below_detection_threshold_is_not_screened(tmp_path):
    r = pipeline.process_photo(fish_photo(), T, FakeScreener("Skin erosion", 0.1), tmp_path / "d.jpg")
    assert r["ok"] and r["top"] is None


@pytest.fixture(scope="module")
def real_screener(tmp_path_factory):
    with pytest.MonkeyPatch.context() as env:
        env.setenv("YOLO_CONFIG_DIR", str(tmp_path_factory.mktemp("ultralytics")))
        env.setenv("YOLO_AUTOINSTALL", "false")
        screener = Screener(MODELS_DIR / "yolov8s_best.pt")
        assert screener.available, screener.error
        assert set(screener.names.values()) == {"Healthy", "Aeromonas", "TiLV"}
        yield screener


@pytest.mark.parametrize(("fish", "expected"), [
    ("fish1-skin-erosion", "Skin erosion"), ("fish2-skin-erosion", "Skin erosion"),
    ("fish3-red-sores", "Red sores"), ("fish4-red-sores", "Red sores"),
    ("fish5-no-defect", "Healthy"), ("fish6-no-defect", "Healthy"),
])
@pytest.mark.parametrize("side", ["A", "B"])
def test_real_model_screens_demo_photos(tmp_path, real_screener, fish, side, expected):
    photo = Path(__file__).resolve().parents[2] / "docs" / "demo-photos" / f"{fish}-side{side}.jpg"
    annotated = tmp_path / "real-screened.jpg"
    result = pipeline.process_photo(quality.load(photo), T, real_screener, annotated)
    assert result["ok"] and result["annotated"]
    assert result["top"]["cls"] == expected
    assert result["top"]["conf"] >= T.det_conf
    assert cv2.imread(str(annotated)) is not None


class TwoBoxScreener(FakeScreener):
    """Whole fish boxed Healthy with high confidence plus a lesion boxed "skin erosion"."""

    def predict(self, img, conf):
        h, w = img.shape[:2]
        dets = [{"cls": "Healthy", "conf": 0.8, "box": [0, 0, w, h]},
                {"cls": "Skin erosion", "conf": 0.4, "box": [0, 0, w // 4, h // 4]}]
        return [d for d in dets if d["conf"] >= conf]


def test_defect_precedence_and_detection_cutoff_match_base_no_board_path(tmp_path):
    # e0ed8d8 screened the entire photo at det_conf and preferred any remaining
    # defect over Healthy, both within a photo and when the two sides were merged.
    photo = fish_photo()
    at_cutoff = replace(T, det_conf=0.4)
    above_cutoff = replace(T, det_conf=0.41)
    side_a = pipeline.process_photo(photo, at_cutoff, TwoBoxScreener(), tmp_path / "a.jpg")
    filtered = pipeline.process_photo(photo, above_cutoff, TwoBoxScreener(), tmp_path / "filtered.jpg")
    side_b = pipeline.process_photo(photo, at_cutoff, FakeScreener("Healthy", 0.95), tmp_path / "b.jpg")
    assert side_a["top"] == {"cls": "Skin erosion", "conf": 0.4}
    assert filtered["top"] == {"cls": "Healthy", "conf": 0.8}
    assert pipeline.merge_sides([side_a, side_b]) == {
        "cls": "Skin erosion", "conf": 0.4, "sides": 2, "length_cm": None, "area_cm2": None,
    }
    assert all(cv2.imread(str(tmp_path / name)) is not None for name in ("a.jpg", "b.jpg", "filtered.jpg"))


@pytest.mark.parametrize(("photo_options", "issue"), [({"blur": True}, "blurry"), ({"dark": True}, "too dark")])
def test_quality_issue_is_a_note_on_a_screened_photo(tmp_path, photo_options, issue):
    r = pipeline.process_photo(fish_photo(**photo_options), T, FakeScreener("Skin erosion", 0.8),
                               tmp_path / "quality.jpg")
    assert r["ok"] and r["top"] == {"cls": "Skin erosion", "conf": 0.8}
    assert any(reason.startswith("Quality note:") and issue in reason.lower() for reason in r["reasons"])


def test_small_photo_is_annotated_at_a_readable_size(tmp_path):
    small = cv2.resize(fish_photo(), (480, 200))
    pipeline.process_photo(small, T, FakeScreener("Skin erosion", 0.8), tmp_path / "h.jpg")
    assert max(cv2.imread(str(tmp_path / "h.jpg")).shape[:2]) >= 960
