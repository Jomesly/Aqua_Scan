import asyncio
import csv
import io
import json
import re
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from inspect import signature
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fakes import FakeScreener
from fastapi.testclient import TestClient

from tilapiers.db import Database
from tilapiers.main import create_app
from tilapiers.rules import harvest
from tilapiers.rules.health import BATCH_NOTE, BATCH_READINESS_NOTE
from tilapiers.rules.thresholds import Thresholds
from tilapiers.services import Invalid, NotFound, Services
from tilapiers.vision.pipeline import _mask_centroid, place_tags, process_batch_photo
from tilapiers.vision.segmentation import NMS_IOU, SEG_CONF


class FakeSegmenter:
    available = True

    def __init__(self, fish=(), found=None):
        self.fish = list(fish)
        self.found = len(self.fish) if found is None else found

    def predict(self, _img, conf):
        assert conf == 0.45
        return self.fish, self.found


def detected_fish(x, y, width=48, height=48, score=0.95):
    return {
        "box": [x, y, x + width, y + height],
        "seg_conf": score,
        "rect": (x, y, width, height),
        "mask": np.full((height, width), 255, dtype=np.uint8),
    }


class MustNotScreen(FakeScreener):
    def predict(self, *_args, **_kwargs):
        pytest.fail("Batch uploads must never run lesion screening")


@pytest.fixture
def batch_service(settings):
    settings.data_dir.mkdir(parents=True)
    with closing(Database(settings.db_path)) as db:
        yield Services(db, settings, FakeScreener(), FakeSegmenter())


@pytest.fixture
def batch_round(batch_service):
    pond = batch_service.create_pond({"name": "Batch pond"})
    return batch_service.create_round(pond["id"], {"capture_mode": "batch"}, "operator")


@pytest.fixture
def photo():
    return np.full((240, 360, 3), 120, dtype=np.uint8)


@pytest.fixture
def jpeg(photo):
    ok, data = cv2.imencode(".jpg", photo)
    assert ok
    return data.tobytes()


def test_batch_thresholds_match_the_frontend():
    js = Path(__file__).resolve().parents[2] / "frontend/src/lib/batchPostProcess.js"
    constants = dict(re.findall(r"export const (DEFAULT_SEG_CONF|DEFAULT_NMS_IOU) = ([\d.]+);",
                                js.read_text(encoding="utf-8")))
    params = signature(process_batch_photo).parameters
    assert "screener" not in params
    assert SEG_CONF == Thresholds().batch_seg_conf == params["seg_conf"].default == float(constants["DEFAULT_SEG_CONF"]) == 0.45
    assert NMS_IOU == float(constants["DEFAULT_NMS_IOU"]) == 0.55


def test_no_tilapia_explains_threshold_and_persists_no_fish(batch_service, batch_round, photo, jpeg, tmp_path):
    svc = batch_service
    annotated = tmp_path / "empty-annotation.jpg"
    result = process_batch_photo(photo, svc.thresholds(), svc.segmenter, annotated)
    assert result["ok"] and result["annotated"]
    assert cv2.imread(str(annotated)) is not None
    assert result["fish_count"] == 0
    assert any("No tilapia found" in reason and "45%" in reason for reason in result["reasons"])

    saved = svc.upload_batch_photo(batch_round["id"], jpeg)
    assert saved["batch"]["fish_count"] == 0
    assert saved["round"]["fish"] == []
    assert saved["round"]["batches"] == []


def test_batch_counts_tilapia_in_six_band_reading_order(batch_service, batch_round, jpeg):
    svc = batch_service
    svc.screener = MustNotScreen()
    later_band = detected_fish(0, 45, score=0.68)
    upper_right = detected_fish(110, 0, score=0.82)
    upper_left = detected_fish(30, 13, score=0.91)
    svc._segmenter = FakeSegmenter([later_band, upper_right, upper_left])
    uploaded = svc.upload_batch_photo(batch_round["id"], jpeg)
    batch, round_view = uploaded["batch"], uploaded["round"]

    assert batch["fish_count"] == 3
    assert {"healthy_count", "flagged_count"}.isdisjoint(batch)
    assert not any(re.search(r"not screened|screening model", reason, re.I) for reason in batch["reasons"])
    assert [(f["index"], f["cls"], f["status"], f["conf"], f["seg_conf"]) for f in batch["fish"]] == [
        (1, "Tilapia", "Counted", 0.91, 0.91), (2, "Tilapia", "Counted", 0.82, 0.82),
        (3, "Tilapia", "Counted", 0.68, 0.68),
    ]
    assert [f["box"] for f in batch["fish"]] == [[30, 13, 78, 61], [110, 0, 158, 48], [0, 45, 48, 93]]
    assert [f["code"] for f in round_view["fish"]] == ["B1-01", "B1-02", "B1-03"]
    assert round_view["batches"][0]["id"] == batch["id"]
    assert round_view["assessment"]["health"]["status"] == "Count only"
    assert round_view["assessment"]["summary"]["status_counts"] == {"Counted": 3}
    assert all(f["status"] == "Counted" and f["reasons"] == [BATCH_NOTE] for f in round_view["fish"])
    stored = [f["photos"][0] for f in round_view["fish"]]
    for p, public in zip(stored, batch["fish"], strict=True):
        assert p["side"] == "A" and p["top"] is None
        assert {key: p["batch"][key] for key in public} == public
    for kind in ("raw", "annotated"):
        files = {svc.photo_file(p["id"], kind) for p in stored}
        assert len(files) == 1
        assert cv2.imread(files.pop()) is not None


def test_batch_discloses_pre_cap_count(batch_service, photo, tmp_path):
    fish = [detected_fish(x, y, 24, 24) for y in range(0, 200, 40) for x in range(0, 300, 30)]
    segmenter = FakeSegmenter(fish, found=61)
    result = process_batch_photo(photo, batch_service.thresholds(), segmenter, tmp_path / "cap.jpg")
    assert result["fish_count"] == len(result["fish"]) == 50
    assert "Showing the 50 clearest fish of 61 found." in result["reasons"]


def test_edge_fish_with_a_narrow_box_is_counted_without_screening(batch_service, photo, tmp_path):
    tiny = detected_fish(0, 0, width=30, height=90, score=0.47)
    result = process_batch_photo(photo, batch_service.thresholds(), FakeSegmenter([tiny]),
                                 tmp_path / "tiny.jpg")
    assert result["fish_count"] == 1
    assert result["fish"] == [{"index": 1, "box": [0, 0, 30, 90], "seg_conf": 0.47,
                               "cls": "Tilapia", "conf": 0.47, "status": "Counted"}]


def test_batch_counts_a_small_distant_group_instead_of_reading_it_as_fragments(batch_service, photo, tmp_path):
    # 360 x 240 photo: each box is ~2% of the frame, under Smart Capture's 2.5% routing floor.
    group = [detected_fish(10 + 110 * i, 20, width=42, height=41, score=0.80) for i in range(3)]
    result = process_batch_photo(photo, batch_service.thresholds(), FakeSegmenter(group), tmp_path / "group.jpg")
    assert result["fish_count"] == 3
    assert not any("No tilapia found" in r for r in result["reasons"])
    one = process_batch_photo(photo, batch_service.thresholds(),
                              FakeSegmenter([detected_fish(10, 20, width=42, height=41, score=0.80)]),
                              tmp_path / "one.jpg")
    assert one["fish_count"] == 1


def test_unavailable_segmenter_explains_why_nothing_was_counted(batch_service, photo, tmp_path):
    segmenter = SimpleNamespace(available=False)
    result = process_batch_photo(photo, batch_service.thresholds(), segmenter, tmp_path / "unavailable.jpg")
    assert result["fish_count"] == 0 and result["fish"] == []
    assert "Batch model unavailable: fish not counted." in result["reasons"]


def test_mask_centroid_uses_mask_offset_and_falls_back_for_an_empty_mask():
    fish = detected_fish(30, 40, 24, 24)
    fish["mask"][:] = 0
    assert _mask_centroid(fish) == (42, 52)
    fish["mask"][3:6, 7:10] = 255
    assert _mask_centroid(fish) == (38, 44)


def test_place_tags_centres_and_clamps_to_the_image():
    assert place_tags([(50, 40), (0, 0), (99, 79)], [(20, 10)] * 3, 100, 80) == [
        (40, 35, 60, 45), (0, 0, 20, 10), (80, 70, 100, 80),
    ]
    assert place_tags([(2, 3)], [(200, 100)], 100, 80) == [(0, 0, 100, 80)]


def test_place_tags_shifts_overlapping_labels_down_then_up():
    assert place_tags([(50, 40)] * 3, [(20, 10)] * 3, 100, 80) == [
        (40, 35, 60, 45), (40, 47, 60, 57), (40, 23, 60, 33),
    ]


def test_annotation_draws_an_aqua_outline_and_centres_tag_on_the_mask(batch_service, tmp_path):
    photo = np.full((640, 960, 3), 120, dtype=np.uint8)
    fish = detected_fish(100, 100, width=240, height=180)
    fish["mask"][:] = 0
    fish["mask"][10:111, 10:111] = 255  # Mask centre (160, 160) differs from box centre (220, 190).
    annotated = tmp_path / "aqua.jpg"
    result = process_batch_photo(photo, batch_service.thresholds(), FakeSegmenter([fish]), annotated)
    assert result["annotated"]
    image = cv2.imread(str(annotated))
    assert image is not None and image.shape == photo.shape
    # JPEG can shift individual channels slightly. Choose a straight edge away from the tag.
    np.testing.assert_allclose(image[130:190, 110].mean(axis=0), (208, 224, 64), atol=30)
    tag_area = image[145:175, 130:195].astype(int)
    teal_y, teal_x = np.where(np.max(np.abs(tag_area - (128, 128, 0)), axis=2) <= 30)
    assert len(teal_x) > 100
    assert (130 + teal_x.mean(), 145 + teal_y.mean()) == pytest.approx((160, 160), abs=4)


def test_batch_upload_rejects_single_mode(batch_service, batch_round, jpeg):
    round_view = batch_service.create_round(batch_round["pond_id"], {}, "operator")
    assert round_view["capture_mode"] == "single"
    with pytest.raises(Invalid, match="takes single-fish photos"):
        batch_service.upload_batch_photo(round_view["id"], jpeg)


def test_single_photo_upload_rejects_batch_fish_before_screening(batch_service, batch_round, jpeg):
    svc = batch_service
    svc.screener = MustNotScreen()
    svc._segmenter = FakeSegmenter([detected_fish(0, 0)])
    batch = svc.upload_batch_photo(batch_round["id"], jpeg)["round"]
    with pytest.raises(Invalid, match="takes batch photos only. Use a Single fish round for lesion screening"):
        svc.upload_photo(batch["fish"][0]["id"], "B", jpeg)
    assert svc.get_round(batch_round["id"])["fish"] == batch["fish"]


@pytest.mark.parametrize("mode", ["batch", "single"])
def test_round_at_readiness_cutoffs_keeps_mode_specific_notes(batch_service, batch_round, jpeg, mode):
    svc = batch_service
    pond_id = batch_round["pond_id"]
    earlier = svc.create_round(pond_id, {"days_of_culture": 150}, "operator")
    svc.add_fish(earlier["id"], {"scale_weight_g": 240})
    svc.complete_round(earlier["id"])

    measurements = {"scale_weight_g": 320, "ruler_length_cm": 28}
    current = svc.create_round(pond_id, {"capture_mode": mode, "days_of_culture": 190}, "operator")
    rid = current["id"]
    if mode == "batch":
        svc.screener = MustNotScreen()
        svc._segmenter = FakeSegmenter([detected_fish(0, 0), detected_fish(50, 0)])
        for fish in svc.upload_batch_photo(rid, jpeg)["round"]["fish"]:
            svc.update_fish(fish["id"], measurements)
        expected_note = BATCH_READINESS_NOTE
    else:
        svc.screener = FakeScreener("Red sores", 0.93)
        added = [svc.add_fish(rid, measurements) for _ in range(2)]
        for fish in added:
            svc.upload_photo(fish["id"], "A", jpeg)
            screened = svc.get_fish(fish["id"])
            assert screened["status"] == "Needs action"
            assert screened["photos"][0]["top"] == {"cls": "Red sores", "conf": 0.93}
            assert screened["photos"][0]["reasons"] == [
                "Quality note: Photo is blurry: hold the phone steady on the stand and tap to focus on the fish.",
            ]
        svc.screener = FakeScreener("Red sores", 0.01)
        svc.upload_photo(added[0]["id"], "B", jpeg)
        unscreened = svc.get_fish(added[0]["id"])["photos"][1]
        assert unscreened["top"] is None
        assert "No fish class above the detection threshold (25%): fish not screened." in unscreened["reasons"]
        expected_note = "Readiness cutoffs met, but pond health is Needs action: health review needed before harvest."

    readiness = svc.get_round(rid)["assessment"]["readiness"]
    assert readiness["status"] == harvest.SIZE_REVIEW
    assert readiness["met"] == len(readiness["criteria"]) == 5
    assert readiness["notes"][0] == expected_note
    assert "Days of culture exceed the usual culture period." in readiness["notes"]
    assert svc.complete_round(rid)["assessment"]["readiness"] == readiness
    stored = svc.db.one("SELECT snapshot_json FROM rounds WHERE id = ?", (rid,))["snapshot_json"]
    assert json.loads(stored)["readiness"] == readiness


@pytest.fixture
def legacy_batch(batch_service, batch_round, jpeg):
    svc = batch_service
    rid = batch_round["id"]
    svc._segmenter = FakeSegmenter([detected_fish(0, 0, score=0.81), detected_fish(50, 0, score=0.67)])
    svc.upload_batch_photo(rid, jpeg)
    completed = svc.complete_round(rid)
    snapshot = completed["assessment"]
    del snapshot["capture_mode"], snapshot["summary"]["tilapia_count"]
    snapshot["health"].update(status="Needs action", n=2, refer_count=1, screened_share=1.0, watch_share=0.5)
    snapshot["summary"].update(n_screened=2, classes={"Healthy": 1, "Red sores": 1, "Skin erosion": 0},
                               status_counts={"Normal": 1, "Needs action": 1})
    svc.db.update("rounds", rid, {"snapshot_json": json.dumps(snapshot), "tech_health": "Needs action"})
    for fish, cls, batch_status, status, signs in zip(
        completed["fish"], ("Healthy", "Red sores"), ("Healthy", "Flagged"), ("Normal", "Needs action"),
        ("none", "red_sores"), strict=True,
    ):
        svc.db.update("fish", fish["id"], {"cls": cls, "conf": 0.97, "status": status, "tech_signs": signs,
                                           "reasons_json": json.dumps([f"{cls} screening result."])})
        pid = fish["photos"][0]["id"]
        result = json.loads(svc.db.one("SELECT result_json FROM photos WHERE id = ?", (pid,))["result_json"])
        result.update(top={"cls": cls, "conf": 0.97}, reasons=[
            "Quality note: photo is blurry.", "1 fish not screened: too small.", "Screening model unavailable.",
        ])
        del result["batch"]["cls"], result["batch"]["conf"]
        result["batch"]["status"] = batch_status
        svc.db.update("photos", pid, {"result_json": json.dumps(result)})
    return rid


def test_legacy_batch_assessments_are_count_only_without_db_writes(batch_service, legacy_batch):
    svc = batch_service
    statements = (
        "SELECT * FROM rounds WHERE id = ?",
        "SELECT * FROM fish WHERE round_id = ? ORDER BY id",
        "SELECT p.* FROM photos p JOIN fish f ON f.id = p.fish_id WHERE f.round_id = ? ORDER BY p.id",
    )
    before = [svc.db.all(sql, (legacy_batch,)) for sql in statements]
    round_view = svc.get_round(legacy_batch)
    assessment = round_view["assessment"]
    assert assessment["health"]["status"] == "Count only"
    assert assessment["summary"]["n_screened"] == 0
    assert assessment["summary"]["tilapia_count"] == 2
    assert assessment["summary"]["status_counts"] == {"Counted": 2}
    assert all(f["status"] == "Counted" and f["reasons"] == [BATCH_NOTE] for f in round_view["fish"])
    assert len(round_view["batches"]) == 1
    batch = round_view["batches"][0]
    assert batch["fish_count"] == 2
    assert batch["reasons"] == ["Quality note: photo is blurry."]
    assert {"healthy_count", "flagged_count"}.isdisjoint(batch)

    overview = svc.pond_overview(round_view["pond_id"])
    assert overview["latest"]["assessment"] == assessment
    for brief in (overview["latest"], overview["rounds"][0], svc.dashboard()["ponds"][0]["latest"]):
        assert (brief["capture_mode"], brief["health"], brief["tech_health"]) == ("batch", "Count only", None)
    assert [svc.db.all(sql, (legacy_batch,)) for sql in statements] == before


def test_legacy_batch_round_detail_hides_technician_health(batch_service, legacy_batch):
    assert batch_service.get_round(legacy_batch).get("tech_health") is None


def test_legacy_batch_readiness_replaces_health_note_without_rewriting_snapshot(batch_service, legacy_batch):
    svc = batch_service
    read_snapshot = "SELECT snapshot_json FROM rounds WHERE id = ?"
    snapshot = json.loads(svc.db.one(read_snapshot, (legacy_batch,))["snapshot_json"])
    legacy_readiness = harvest.readiness([320, 320], 1.46, 190, {"latest_sgr": 1.0}, "Needs action")
    assert "pond health is Needs action" in legacy_readiness["notes"][0]
    snapshot["readiness"] = legacy_readiness
    stored = json.dumps(snapshot)
    svc.db.update("rounds", legacy_batch, {"snapshot_json": stored})

    round_view = svc.get_round(legacy_batch)
    overview = svc.pond_overview(round_view["pond_id"])
    dashboard = svc.dashboard()
    expected = {**legacy_readiness, "notes": [BATCH_READINESS_NOTE, *legacy_readiness["notes"][1:]]}
    assert round_view["assessment"]["readiness"] == overview["latest"]["assessment"]["readiness"] == expected
    assert dashboard["ponds"][0]["latest"]["readiness"] == legacy_readiness["status"]
    for view in (round_view, overview, dashboard):
        assert "Needs action" not in json.dumps(view)
    assert svc.db.one(read_snapshot, (legacy_batch,))["snapshot_json"] == stored


def test_legacy_batch_photos_expose_only_counting_metadata(batch_service, legacy_batch):
    round_view = batch_service.get_round(legacy_batch)
    for fish in round_view["fish"]:
        assert fish["cls"] is None and fish["conf"] is None
        photo = fish["photos"][0]
        assert (photo["batch"].get("cls"), photo["batch"]["status"], photo["batch"].get("conf")) == (
            "Tilapia", "Counted", photo["batch"]["seg_conf"],
        )
        assert photo["top"] is None
        assert photo["reasons"] == ["Quality note: photo is blurry."]


def test_get_fish_normalises_legacy_batch_fish_without_rewriting_rows(batch_service, legacy_batch):
    svc = batch_service
    fish_sql = "SELECT * FROM fish WHERE round_id = ? AND status = 'Needs action'"
    photo_sql = "SELECT result_json FROM photos WHERE fish_id = ? AND current = 1"
    stored_fish = svc.db.one(fish_sql, (legacy_batch,))
    assert (stored_fish["cls"], stored_fish["conf"]) == ("Red sores", 0.97)
    stored_photo = svc.db.one(photo_sql, (stored_fish["id"],))

    fish = svc.get_fish(stored_fish["id"])
    assert (fish["status"], fish["reasons"]) == ("Counted", [BATCH_NOTE])
    assert fish["cls"] is None and fish["conf"] is None
    (photo,) = fish["photos"]
    assert (photo["batch"]["cls"], photo["batch"]["status"]) == ("Tilapia", "Counted")
    assert photo["batch"]["conf"] == photo["batch"]["seg_conf"] == 0.67
    assert photo["top"] is None
    assert photo["reasons"] == ["Quality note: photo is blurry."]
    assert svc.db.one(fish_sql, (legacy_batch,)) == stored_fish
    assert svc.db.one(photo_sql, (fish["id"],)) == stored_photo


def test_legacy_batch_is_excluded_from_health_and_screening_agreement(batch_service, legacy_batch, jpeg):
    svc = batch_service
    batch = svc.get_round(legacy_batch)
    evaluation = svc.evaluation()
    assert evaluation["rounds_used"] == 1
    assert evaluation["health"]["n"] == evaluation["screening"]["n_reviewed"] == 0
    assert evaluation["health"]["refer_recall"] is None
    assert evaluation["screening"]["fish_refer_recall"] is None

    svc.screener = FakeScreener("Red sores", 0.93)
    single = svc.create_round(batch["pond_id"], {"capture_mode": "single"}, "operator")
    fish = svc.add_fish(single["id"])
    uploaded = svc.upload_photo(fish["id"], "A", jpeg)
    assert uploaded["photo"]["top"] == {"cls": "Red sores", "conf": 0.93}
    assert uploaded["fish"]["status"] == "Needs action"
    svc.review_fish(fish["id"], "red_sores", "Confirmed", "operator")
    svc.complete_round(single["id"])
    svc.set_round_assessment(single["id"], "Needs action", None, "operator")
    evaluation = svc.evaluation()
    assert evaluation["rounds_used"] == 2
    assert evaluation["health"]["n"] == evaluation["screening"]["n_reviewed"] == 1
    assert evaluation["health"]["accuracy"] == evaluation["screening"]["accuracy"] == 1.0
    assert evaluation["screening"]["fish_refer_recall"] == 1.0


def test_fish_csv_labels_legacy_batch_fish_with_segmenter_confidence(batch_service, legacy_batch, jpeg):
    svc = batch_service
    batch = svc.get_round(legacy_batch)
    single = svc.create_round(batch["pond_id"], {}, "operator")
    fish = svc.add_fish(single["id"])
    svc.upload_photo(fish["id"], "A", jpeg)
    rows = list(csv.DictReader(io.StringIO(svc.export_csv("fish"))))
    by_mode = {mode: [r for r in rows if r["capture_mode"] == mode] for mode in ("batch", "single")}
    assert [(r["cls"], r["status"], float(r["conf"])) for r in by_mode["batch"]] == [
        ("Tilapia", "Counted", 0.81), ("Tilapia", "Counted", 0.67),
    ]
    assert [(r["cls"], r["status"], float(r["conf"])) for r in by_mode["single"]] == [("Healthy", "Normal", 0.9)]
    assert "_result_json" not in rows[0]
    assert list(csv.DictReader(io.StringIO(svc.export_csv("fish", round_id=legacy_batch)))) == by_mode["batch"]


def test_create_round_rejects_explicitly_blank_capture_mode(batch_service, batch_round):
    with pytest.raises(Invalid, match="Capture mode"):
        batch_service.create_round(batch_round["pond_id"], {"capture_mode": ""}, "operator")


def test_completed_round_rejects_batch_upload_and_deletion(batch_service, batch_round, jpeg):
    svc = batch_service
    svc._segmenter = FakeSegmenter([detected_fish(0, 0)])
    rid = batch_round["id"]
    batch = svc.upload_batch_photo(rid, jpeg)["batch"]
    svc.complete_round(rid)

    with pytest.raises(Invalid, match="completed round"):
        svc.upload_batch_photo(rid, jpeg)
    with pytest.raises(Invalid, match="completed round"):
        svc.delete_batch(rid, batch["id"])
    assert len(svc.get_round(rid)["fish"]) == 1


def test_delete_fish_preserves_the_batch_count_and_shared_files(batch_service, batch_round, jpeg):
    svc = batch_service
    svc._segmenter = FakeSegmenter([detected_fish(0, 0), detected_fish(50, 0)])
    rid = batch_round["id"]
    saved = svc.upload_batch_photo(rid, jpeg)["round"]
    first, _ = saved["fish"]
    pid = first["photos"][0]["id"]
    paths = [Path(svc.photo_file(pid, kind)) for kind in ("raw", "annotated")]
    media = [path.read_bytes() for path in paths]

    with pytest.raises(Invalid, match="Delete the batch instead"):
        svc.delete_fish(first["id"])

    after = svc.get_round(rid)
    assert after["fish"] == saved["fish"]
    assert after["batches"] == saved["batches"]
    assert after["batches"][0]["fish_count"] == 2
    assert [path.read_bytes() for path in paths] == media


def test_delete_batch_removes_just_its_fish_and_shared_files(batch_service, batch_round, jpeg):
    svc = batch_service
    svc._segmenter = FakeSegmenter([detected_fish(0, 0), detected_fish(50, 0)])
    rid = batch_round["id"]
    first = svc.upload_batch_photo(rid, jpeg)
    second = svc.upload_batch_photo(rid, jpeg)
    p = first["round"]["fish"][0]["photos"][0]["id"]
    removed_files = [Path(svc.photo_file(p, kind)) for kind in ("raw", "annotated")]

    remaining = svc.delete_batch(rid, first["batch"]["id"])
    assert [f["code"] for f in remaining["fish"]] == ["B2-01", "B2-02"]
    assert [b["id"] for b in remaining["batches"]] == [second["batch"]["id"]]
    assert all(not path.exists() for path in removed_files)
    assert Path(svc.photo_file(remaining["fish"][0]["photos"][0]["id"], "annotated")).exists()
    with pytest.raises(NotFound, match="Batch photo not found"):
        svc.delete_batch(rid, first["batch"]["id"])


def test_delete_batch_leaves_photo_paths_outside_its_round_untouched(batch_service, batch_round, jpeg):
    svc = batch_service
    svc._segmenter = FakeSegmenter([detected_fish(0, 0)])
    round_id = batch_round["id"]
    uploaded = svc.upload_batch_photo(round_id, jpeg)
    photo_id = uploaded["round"]["fish"][0]["photos"][0]["id"]
    next_round = svc.create_round(batch_round["pond_id"], {"capture_mode": "batch"}, "operator")
    other = svc.upload_batch_photo(next_round["id"], jpeg)
    other_photo_id = other["round"]["fish"][0]["photos"][0]["id"]
    other_file = Path(svc.photo_file(other_photo_id, "annotated"))
    outside = svc.settings.data_dir / "outside-uploads.jpg"
    outside.write_bytes(b"keep this file")
    svc.db.update("photos", photo_id, {"path": str(outside), "annotated_path": str(other_file)})

    with pytest.raises(NotFound):
        svc.photo_file(photo_id, "raw")
    deleted = svc.delete_batch(round_id, uploaded["batch"]["id"])
    assert deleted["fish"] == deleted["batches"] == []
    assert outside.read_bytes() == b"keep this file"
    assert other_file.is_file()
    assert svc.get_round(next_round["id"])["batches"] == other["round"]["batches"]


@pytest.fixture
def batch_client(settings, monkeypatch):
    class WorkerSegmenter(FakeSegmenter):
        def predict(self, img, conf):
            with pytest.raises(RuntimeError, match="no running event loop"):
                asyncio.get_running_loop()
            return super().predict(img, conf)

    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "operator-test-password")
    app = create_app(settings, FakeScreener(), WorkerSegmenter([detected_fish(0, 0)]))
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={
            "username": "operator", "password": "operator-test-password",
        }).status_code == 200
        pond = client.post("/api/ponds", json={"name": "Batch API pond"})
        assert pond.status_code == 201
        yield client, pond.json()["id"]


@pytest.mark.parametrize("mode", ["", "unsupported"])
def test_invalid_capture_mode_is_http_422(batch_client, mode):
    client, pond_id = batch_client
    response = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": mode})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "capture_mode"]


def test_batch_upload_contract_and_deletion_over_http(batch_client, jpeg):
    client, pond_id = batch_client
    files = {"file": ("pond.jpg", jpeg, "image/jpeg")}
    single = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "single"})
    assert single.status_code == 201
    rejected = client.post(f"/api/rounds/{single.json()['id']}/batch-photo", files=files)
    assert rejected.status_code == 400
    assert "single-fish" in rejected.json()["detail"]

    batch = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "batch"})
    assert batch.status_code == 201
    round_url = f"/api/rounds/{batch.json()['id']}"
    uploaded = client.post(f"{round_url}/batch-photo", files=files)
    assert uploaded.status_code == 200, uploaded.text
    payload = uploaded.json()
    assert payload["batch"]["fish_count"] == 1
    assert payload["round"]["capture_mode"] == "batch"
    assert len(payload["round"]["fish"]) == 1
    fish = payload["round"]["fish"][0]
    rejected = client.post(f"/api/fish/{fish['id']}/photos/B", files=files)
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == (
        "This round takes batch photos only. Use a Single fish round for lesion screening."
    )
    assert client.get(round_url).json()["fish"] == [fish]
    for kind in ("raw", "annotated"):
        media = client.get(payload["batch"][f"{kind}_url"])
        assert media.status_code == 200 and media.headers["content-type"] == "image/jpeg"
    deleted = client.delete(f"{round_url}/batches/{payload['batch']['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["fish"] == deleted.json()["batches"] == []
    assert client.get(payload["batch"]["raw_url"]).status_code == 404


def test_delete_fish_over_http_rejects_batch_fish_and_allows_single_fish(batch_client, jpeg):
    client, pond_id = batch_client
    batch_round = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "batch"}).json()
    batch_url = f"/api/rounds/{batch_round['id']}"
    uploaded = client.post(f"{batch_url}/batch-photo", files={"file": ("pond.jpg", jpeg, "image/jpeg")})
    assert uploaded.status_code == 200
    saved = uploaded.json()
    (fish,) = saved["round"]["fish"]
    urls = [saved["batch"][f"{kind}_url"] for kind in ("raw", "annotated")]
    before = [client.get(url) for url in urls]
    assert [response.status_code for response in before] == [200, 200]

    rejected = client.delete(f"/api/fish/{fish['id']}")
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == (
        "Fish in a batch photo are removed with their batch photo. Delete the batch instead."
    )
    current = client.get(batch_url).json()
    assert current["fish"] == [fish]
    assert current["batches"][0]["fish_count"] == 1
    for url, original in zip(urls, before, strict=True):
        response = client.get(url)
        assert response.status_code == 200
        assert response.content == original.content

    single_round = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "single"}).json()
    single_url = f"/api/rounds/{single_round['id']}"
    added = client.post(f"{single_url}/fish", json={})
    assert added.status_code == 201
    assert client.delete(f"/api/fish/{added.json()['id']}").status_code == 204
    assert client.get(single_url).json()["fish"] == []


@pytest.mark.parametrize("legacy_status", ["Healthy", "Flagged", "Not screened"])
def test_batch_round_serves_raw_photo_when_the_stored_annotation_is_legacy(batch_client, jpeg, legacy_status):
    client, pond_id = batch_client
    created = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "batch"})
    round_url = f"/api/rounds/{created.json()['id']}"
    uploaded = client.post(f"{round_url}/batch-photo", files={"file": ("pond.jpg", jpeg, "image/jpeg")})
    assert uploaded.status_code == 200
    payload = uploaded.json()
    fresh_round = client.get(round_url).json()
    (fresh,) = fresh_round["batches"]
    (fresh_photo,) = fresh_round["fish"][0]["photos"]
    assert fresh["annotated_url"] == payload["batch"]["annotated_url"]
    assert fresh_photo["annotated_url"] == fresh["annotated_url"]
    assert client.get(fresh["annotated_url"]).status_code == 200
    raw = client.get(fresh["raw_url"])
    assert raw.status_code == 200

    pid = payload["round"]["fish"][0]["photos"][0]["id"]
    svc = client.app.state.services
    db = svc.db
    result = json.loads(db.one("SELECT result_json FROM photos WHERE id = ?", (pid,))["result_json"])
    result["batch"]["status"] = legacy_status
    db.update("photos", pid, {"result_json": json.dumps(result)})

    legacy_round = client.get(round_url).json()
    (legacy,) = legacy_round["batches"]
    (legacy_photo,) = legacy_round["fish"][0]["photos"]
    assert legacy["annotated_url"] is None
    assert legacy_photo["annotated_url"] is None
    with pytest.raises(NotFound, match="Photo not found"):
        svc.photo_file(pid, "annotated")
    assert client.get(fresh_photo["annotated_url"]).status_code == 404
    assert legacy["raw_url"] == fresh["raw_url"]
    response = client.get(legacy["raw_url"])
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == raw.content


def test_count_only_batch_hides_legacy_side_b_and_review_but_single_fish_keeps_them(batch_client, jpeg):
    client, pond_id = batch_client
    files = {"file": ("fish.jpg", jpeg, "image/jpeg")}
    round_urls = {}
    for mode in ("batch", "single"):
        created = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": mode})
        assert created.status_code == 201, created.text
        round_urls[mode] = f"/api/rounds/{created.json()['id']}"

    batch = client.post(f"{round_urls['batch']}/batch-photo", files=files)
    assert batch.status_code == 200, batch.text
    (batch_fish,) = batch.json()["round"]["fish"]
    added = client.post(f"{round_urls['single']}/fish", json={})
    assert added.status_code == 201, added.text
    single_id = added.json()["id"]
    uploaded = client.post(f"/api/fish/{single_id}/photos/B", files=files)
    assert uploaded.status_code == 200, uploaded.text
    single_photo = uploaded.json()["photo"]
    review = {"signs": "red_sores", "note": "Technician observed red sores."}
    reviewed = client.post(f"/api/fish/{single_id}/review", json=review)
    assert reviewed.status_code == 200, reviewed.text

    svc = client.app.state.services
    db = svc.db
    # An older build could save a separately screened side B on a batch fish.
    legacy_photo = db.one("SELECT * FROM photos WHERE id = ?", (single_photo["id"],))
    del legacy_photo["id"]
    legacy_result = json.loads(legacy_photo["result_json"])
    assert legacy_result.get("batch") is None
    quality_note = "Quality note: photo is blurry."
    legacy_result["reasons"] = [quality_note, "1 fish not screened: too small.", "Screening model unavailable."]
    legacy_photo.update(fish_id=batch_fish["id"], result_json=json.dumps(legacy_result))
    side_b_id = db.insert("photos", legacy_photo)
    stored_review = {"tech_signs": review["signs"], "tech_note": review["note"]}
    db.update("fish", batch_fish["id"], stored_review)

    (batch_view,) = client.get(round_urls["batch"]).json()["fish"]
    assert batch_view == svc.get_fish(batch_fish["id"])
    assert (batch_view["status"], batch_view["reasons"], batch_view["cls"], batch_view["conf"]) == (
        "Counted", [BATCH_NOTE], None, None,
    )
    side_a, side_b = batch_view["photos"]
    assert (side_a["side"], side_b["side"], side_b["id"]) == ("A", "B", side_b_id)
    assert side_b["batch"] is None and side_b["top"] is None
    assert side_b["reasons"] == [quality_note]
    assert side_b["annotated_url"] is None
    assert client.get(f"/api/photos/{side_b_id}/annotated").status_code == 404
    assert client.get(side_b["url"]).status_code == 200
    assert (batch_view["tech_signs"], batch_view["tech_note"]) == (None, None)

    (single_view,) = client.get(round_urls["single"]).json()["fish"]
    assert single_view == svc.get_fish(single_id)
    (photo,) = single_view["photos"]
    assert photo["top"] == {"cls": "Healthy", "conf": 0.9}
    assert photo["annotated_url"] == single_photo["annotated_url"]
    assert client.get(photo["annotated_url"]).status_code == 200
    assert (single_view["tech_signs"], single_view["tech_note"]) == tuple(stored_review.values())

    exported = client.get("/api/export/fish.csv")
    assert exported.status_code == 200, exported.text
    rows = {row["capture_mode"]: row for row in csv.DictReader(io.StringIO(exported.text))}
    assert (rows["batch"]["tech_signs"], rows["batch"]["tech_note"]) == ("", "")
    assert (rows["single"]["tech_signs"], rows["single"]["tech_note"]) == tuple(stored_review.values())
    assert db.one("SELECT tech_signs, tech_note FROM fish WHERE id = ?", (batch_fish["id"],)) == stored_review


def test_batch_round_does_not_accept_manually_added_fish_over_http(batch_client):
    client, pond_id = batch_client
    created = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "batch"})
    assert created.status_code == 201
    round_url = f"/api/rounds/{created.json()['id']}"
    response = client.post(f"{round_url}/fish", json={"scale_weight_g": 300})
    assert response.status_code == 400, response.text
    assert client.get(round_url).json()["fish"] == []


def test_batch_upload_over_twenty_megabytes_is_http_413(batch_client):
    client, pond_id = batch_client
    created = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "batch"})
    assert created.status_code == 201
    url = f"/api/rounds/{created.json()['id']}"
    response = client.post(f"{url}/batch-photo", files={
        "file": ("too-large.jpg", b"x" * (20 * 1024 * 1024 + 1), "image/jpeg"),
    })
    assert response.status_code == 413
    assert client.get(url).json()["fish"] == []


@pytest.mark.parametrize(("action", "action_status"), [("complete", 200), ("delete", 204)])
def test_batch_upload_rejects_round_closed_during_screening(batch_client, jpeg, monkeypatch, action, action_status):
    client, pond_id = batch_client
    created = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "batch"})
    assert created.status_code == 201, created.text
    rid = created.json()["id"]
    url = f"/api/rounds/{rid}"
    service = client.app.state.services
    round_dir = service.settings.uploads_dir / f"round_{rid}"
    screening = Event()
    resume = Event()

    def delayed_screening(*args, **kwargs):
        screening.set()
        assert resume.wait(10), "Round action did not finish during screening"
        return process_batch_photo(*args, **kwargs)

    monkeypatch.setattr("tilapiers.vision.pipeline.process_batch_photo", delayed_screening)
    with ThreadPoolExecutor(max_workers=1) as executor:
        upload = executor.submit(client.post, f"{url}/batch-photo", files={"file": ("batch.jpg", jpeg, "image/jpeg")})
        try:
            assert screening.wait(10), "Batch upload did not reach screening"
            assert len(list(round_dir.glob("batch_*.jpg"))) == 1
            response = client.post(f"{url}/complete") if action == "complete" else client.delete(url)
            assert response.status_code == action_status, response.text
        finally:
            resume.set()
        result = upload.result(timeout=10)

    assert service.db.all("SELECT id FROM fish WHERE round_id = ?", (rid,)) == []
    assert not any(path.is_file() for path in round_dir.rglob("*"))
    assert result.status_code == 400, result.text


@pytest.mark.parametrize("archived_stamp", [None, 1_735_689_599.0, 1_735_689_600.0],
                         ids=["empty-round", "different-media-filenames", "same-media-filenames"])
def test_batch_screened_across_restore_cannot_change_restored_round_or_media(
    batch_client, jpeg, photo, monkeypatch, archived_stamp,
):
    client, pond_id = batch_client
    created = client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "batch"})
    assert created.status_code == 201, created.text
    round_id = created.json()["id"]
    round_url = f"/api/rounds/{round_id}"
    service = client.app.state.services
    uploads = service.settings.uploads_dir
    if archived_stamp is not None:
        monkeypatch.setattr("tilapiers.services.time", SimpleNamespace(time=lambda: archived_stamp))
        original = client.post(f"{round_url}/batch-photo", files={"file": ("original.jpg", jpeg, "image/jpeg")})
        assert original.status_code == 200, original.text
    monkeypatch.setattr("tilapiers.services.time", SimpleNamespace(time=lambda: 1_735_689_600.0))

    expected_files = {path: path.read_bytes() for path in uploads.rglob("*.jpg")}
    backup = client.get("/api/backup")
    assert backup.status_code == 200, backup.text
    if archived_stamp is not None:
        batch_id = original.json()["batch"]["id"]
        deleted = client.delete(f"{round_url}/batches/{batch_id}")
        assert deleted.status_code == 200, deleted.text
        assert not any(uploads.rglob("*.jpg"))

    screening = Event()
    resume = Event()

    def pause_screening(*args, **kwargs):
        result = process_batch_photo(*args, **kwargs)
        screening.set()
        assert resume.wait(10), "Restore did not finish while screening was paused"
        return result

    monkeypatch.setattr("tilapiers.vision.pipeline.process_batch_photo", pause_screening)
    ok, replacement = cv2.imencode(".jpg", cv2.bitwise_not(photo))
    assert ok
    with closing(TestClient(client.app)) as upload_client, ThreadPoolExecutor(max_workers=1) as executor:
        upload_client.cookies.update(client.cookies)
        upload = executor.submit(upload_client.post, f"{round_url}/batch-photo", files={
            "file": ("replacement.jpg", replacement.tobytes(), "image/jpeg"),
        })
        try:
            assert screening.wait(10), "Upload did not reach batch screening"
            pending = service.settings.data_dir / ".pending"
            assert len(list(pending.glob("*.jpg"))) == 1
            restored = client.post("/api/restore", files={"file": ("backup.zip", backup.content, "application/zip")})
            assert restored.status_code == 200, restored.text
            expected_round = service.get_round(round_id)
            assert len(expected_round["fish"]) == int(archived_stamp is not None)
            assert {path: path.read_bytes() for path in uploads.rglob("*.jpg")} == expected_files
        finally:
            resume.set()
        result = upload.result(timeout=10)

    assert result.status_code == 400, result.text
    assert result.json()["detail"] == "A backup was restored while the photo was being processed. Upload it again."
    assert service.get_round(round_id) == expected_round
    assert not any(pending.glob("*.jpg"))
    assert set(uploads.rglob("*.jpg")) == set(expected_files)
    for path, data in expected_files.items():
        assert path.read_bytes() == data, f"Restored photo changed: {path.name}"


def test_backup_includes_every_photo_in_snapshot_during_batch_delete(
    batch_service, batch_round, jpeg, monkeypatch, tmp_path,
):
    service = batch_service
    service._segmenter = FakeSegmenter([detected_fish(0, 0), detected_fish(50, 0)])
    round_id = batch_round["id"]
    batch_id = service.upload_batch_photo(round_id, jpeg)["batch"]["id"]
    uploads = service.settings.uploads_dir
    media = {path: path.read_bytes() for path in uploads.rglob("*.jpg")}
    assert len(media) == 2
    snapshot_written = Event()
    deletion_reached_lock_or_finished = Event()
    lock = service._round_lock
    write = zipfile.ZipFile.write

    class ObservedRoundLock:
        def __enter__(self):
            if not lock.acquire(blocking=False):
                deletion_reached_lock_or_finished.set()
                lock.acquire()

        def __exit__(self, *_exc):
            lock.release()

    def write_with_concurrent_delete(archive, filename, arcname=None):
        write(archive, filename, arcname)
        if arcname == "tilapiers.db":
            snapshot_written.set()
            assert deletion_reached_lock_or_finished.wait(10), "Delete did not reach the snapshot race"

    monkeypatch.setattr(service, "_round_lock", ObservedRoundLock())
    monkeypatch.setattr(zipfile.ZipFile, "write", write_with_concurrent_delete)
    with ThreadPoolExecutor(max_workers=2) as executor:
        backup = executor.submit(service.backup_zip)
        assert snapshot_written.wait(10), "Backup did not write the database snapshot"
        deleted = executor.submit(service.delete_batch, round_id, batch_id)
        deleted.add_done_callback(lambda _future: deletion_reached_lock_or_finished.set())
        blob = backup.result(timeout=10)
        assert deleted.result(timeout=10)["fish"] == []

    assert not any(uploads.rglob("*.jpg"))
    snapshot = tmp_path / "snapshot.db"
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        snapshot.write_bytes(archive.read("tilapiers.db"))
        with closing(sqlite3.connect(snapshot)) as db:
            photos = db.execute("SELECT path, annotated_path FROM photos").fetchall()
        assert len(photos) == 2
        for row in photos:
            for name in row:
                path = Path(name)
                assert archive.read(f"uploads/{path.relative_to(uploads).as_posix()}") == media[path]


def test_concurrent_batch_uploads_in_the_same_millisecond_keep_independent_ids_numbers_and_media(
    batch_service, batch_round, jpeg, monkeypatch,
):
    monkeypatch.setattr("tilapiers.services.time", SimpleNamespace(time=lambda: 1_735_689_600.0))
    svc = batch_service
    svc._segmenter = FakeSegmenter([detected_fish(0, 0)])
    rid = batch_round["id"]
    both_screening = Barrier(2, timeout=10)

    def overlapping_screening(*args, **kwargs):
        both_screening.wait()
        return process_batch_photo(*args, **kwargs)

    monkeypatch.setattr("tilapiers.vision.pipeline.process_batch_photo", overlapping_screening)
    with ThreadPoolExecutor(max_workers=2) as executor:
        uploads = [executor.submit(svc.upload_batch_photo, rid, jpeg) for _ in range(2)]
        batches = [upload.result(timeout=15)["batch"] for upload in uploads]

    assert len({batch["id"] for batch in batches}) == 2
    assert {batch["n"] for batch in batches} == {1, 2}
    round_view = svc.get_round(rid)
    assert {fish["code"] for fish in round_view["fish"]} == {"B1-01", "B2-01"}
    assert [batch["fish_count"] for batch in round_view["batches"]] == [1, 1]
    photos = [fish["photos"][0] for fish in round_view["fish"]]
    files = {Path(svc.photo_file(photo["id"], kind)) for photo in photos for kind in ("raw", "annotated")}
    assert len(files) == 4
    assert set((svc.settings.uploads_dir / f"round_{rid}").iterdir()) == files
    assert all(cv2.imread(str(path)) is not None for path in files)


def test_opening_a_pre_batch_file_migrates_existing_rounds_to_single(settings):
    settings.data_dir.mkdir(parents=True)
    with closing(Database(settings.db_path)) as db:
        pond = db.insert("ponds", {"name": "Legacy pond"})
    with closing(sqlite3.connect(settings.db_path)) as legacy, legacy:
        legacy.execute("ALTER TABLE rounds DROP COLUMN capture_mode")
        rid = legacy.execute("INSERT INTO rounds (pond_id, sampled_at, created_at) VALUES (?, ?, ?)",
                             (pond, "2025-01-01", 1)).lastrowid

    for _ in range(2):
        with closing(Database(settings.db_path)) as db:
            round_view = Services(db, settings, FakeScreener()).get_round(rid)
            assert round_view["capture_mode"] == "single"
            assert round_view["batches"] == []


def test_backup_restore_rebases_shared_batch_files_and_keeps_batch_fish(batch_service, batch_round, jpeg, tmp_path):
    svc = batch_service
    svc.create_user({"username": "operator", "password": "test-password", "full_name": "Test operator"})
    svc._segmenter = FakeSegmenter([detected_fish(0, 0), detected_fish(50, 0)])
    rid = batch_round["id"]
    original = svc.upload_batch_photo(rid, jpeg)
    p = original["round"]["fish"][0]["photos"][0]["id"]
    data = svc.backup_zip()
    destination = tmp_path / "restore"
    destination.mkdir()
    settings = replace(svc.settings, data_dir=destination, db_path=destination / "tilapiers.db",
                       uploads_dir=destination / "uploads")

    with closing(Database(settings.db_path)) as db:
        restored = Services(db, settings, FakeScreener())
        restored.restore_zip(data)
        round_view = restored.get_round(rid)
        assert round_view["capture_mode"] == "batch"
        assert round_view["batches"] == original["round"]["batches"]
        assert [f["code"] for f in round_view["fish"]] == ["B1-01", "B1-02"]
        for kind in ("raw", "annotated"):
            path = Path(restored.photo_file(p, kind))
            assert path.is_relative_to(settings.uploads_dir)
            assert path.read_bytes() == Path(svc.photo_file(p, kind)).read_bytes()
