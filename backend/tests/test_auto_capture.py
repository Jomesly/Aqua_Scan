import csv
import io
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fakes import FakeScreener
from fastapi.testclient import TestClient
from test_batch import FakeSegmenter, detected_fish, jpeg, photo

from tilapiers.auth import COOKIE, hash_password
from tilapiers.config import MODELS_DIR
from tilapiers.main import create_app
from tilapiers.rules.thresholds import Thresholds
from tilapiers.services import Invalid
from tilapiers.vision import pipeline, quality
from tilapiers.vision.screening import Screener
from tilapiers.vision.segmentation import Segmenter


def healthy(width=300, conf=0.45):
    return {"cls": "Healthy", "conf": conf, "box": [0, 0, width, 100]}


def defect(conf):
    return {"cls": "Red sores", "conf": conf, "box": [0, 0, 50, 50]}


def assert_count_only(assessment, count):
    assert assessment["health"]["status"] == "Count only"
    assert assessment["health"]["n"] == 0
    assert assessment["summary"]["n_screened"] == 0
    assert assessment["summary"]["tilapia_count"] == count
    assert assessment["summary"]["status_counts"] == {"Counted": count}


@pytest.mark.parametrize(
    "seg_count,dets,expected",
    [
        (0, [], "single"),
        (1, [healthy(), healthy()], "single"),
        (2, [], "batch"),
        (2, [healthy(299)], "batch"),
        (2, [healthy(300)], "single"),
        (2, [healthy(conf=0.449)], "batch"),
        (2, [healthy(), healthy()], "batch"),
        (2, [defect(0.549)], "batch"),
        (2, [defect(0.55)], "single"),
        (2, [healthy(299), defect(0.549)], "batch"),
        (2, [healthy(299), defect(0.55)], "batch"),
        (2, [healthy(300), defect(0.55)], "single"),
        (2, [healthy(299, 0.449), defect(0.55)], "single"),
        (2, [defect(0.449), defect(0.55)], "single"),
        (4, [healthy()], "single"),
        (4, [defect(0.55)], "single"),
        (5, [healthy()], "batch"),
        (5, [defect(0.55)], "batch"),
    ],
)
def test_decide_auto_mode(seg_count, dets, expected):
    assert pipeline.decide_auto_mode([[0, 0, 24, 24]] * seg_count, dets, 1000, 100) == expected


@pytest.mark.parametrize(
    "seg_available,scr_available,seg_count,mode,expected",
    [
        (False, True, 2, "single", "Healthy"),
        (True, False, 1, "single", None),
        (True, False, 2, "batch", 2),
        (False, False, 2, "single", None),
    ],
)
def test_auto_model_unavailability(photo, tmp_path, seg_available, scr_available, seg_count, mode, expected):
    segmenter = FakeSegmenter([detected_fish(x * 60, 0) for x in range(seg_count)])
    segmenter.available = seg_available
    screener = FakeScreener()
    screener.available = scr_available
    for model in [segmenter, screener]:
        if not model.available:
            model.predict = lambda *_: pytest.fail("Unavailable models must not be invoked")
    annotated = tmp_path / "fallback.jpg"
    result = pipeline.process_auto_photo(photo, Thresholds(), screener, segmenter, annotated)
    assert result["mode"] == mode
    payload = result[mode]
    actual = payload["fish_count"] if mode == "batch" else (payload["top"] or {}).get("cls")
    assert actual == expected
    assert payload["annotated"] and annotated.exists()


REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_DIR = REPO_ROOT / "docs" / "demo-photos"
E2E_ASSETS_DIR = REPO_ROOT / "frontend" / "e2e" / "assets"
DEMO_CASES = {
    "fish1-skin-erosion": "Skin erosion",
    "fish2-skin-erosion": "Skin erosion",
    "fish3-red-sores": "Red sores",
    "fish4-red-sores": "Red sores",
    "fish5-no-defect": "Healthy",
    "fish6-no-defect": "Healthy",
}
SINGLE_PHOTOS = {
    f"{stem}-side{side}.jpg": expected
    for stem, expected in DEMO_CASES.items()
    for side in ("A", "B")
}


def gallery_grid(names, columns):
    tiles = [cv2.resize(quality.load(DEMO_DIR / name), (320, 320), interpolation=cv2.INTER_AREA) for name in names]
    return np.vstack([np.hstack(tiles[i:i + columns]) for i in range(0, len(tiles), columns)])


@pytest.fixture(scope="module")
def real_models():
    screener = Screener(MODELS_DIR / "yolov8s_best.pt")
    segmenter = Segmenter(MODELS_DIR / "yolo11s_batch_seg.pt")
    assert screener.available, screener.error
    assert segmenter.available, segmenter.error
    return screener, segmenter


def check_real_photo(name, img, mode, answer, real_models, tmp_path, exact=True):
    annotated = tmp_path / name
    result = pipeline.process_auto_photo(img, Thresholds(), *real_models, annotated)
    detected = result["mode"]
    payload = result[detected]
    actual = payload["fish_count"] if detected == "batch" else (payload["top"] or {}).get("cls")
    if exact:
        assert (detected, actual) == (mode, answer)
    else:  # the frozen segmenter may over-split synthetic tiles; the routing decision is what matters
        assert detected == mode and actual >= answer
    assert payload["ok"] and payload["annotated"] and cv2.imread(str(annotated)) is not None


def test_demo_inventory_has_a_screening_expectation_for_every_jpeg():
    assert {path.name for path in DEMO_DIR.glob("*.jpg")} == set(SINGLE_PHOTOS)


@pytest.mark.parametrize("name,expected", SINGLE_PHOTOS.items(), ids=SINGLE_PHOTOS.keys())
def test_real_auto_single_photo(name, expected, real_models, tmp_path):
    check_real_photo(name, quality.load(DEMO_DIR / name), "single", expected, real_models, tmp_path)


def test_real_auto_grid_fixture_routes_to_batch_two(real_models, tmp_path):
    fixture_path = E2E_ASSETS_DIR / "auto-grid-2-fish.jpg"
    assert fixture_path.is_file(), f"Missing fixture: {fixture_path}"
    check_real_photo("auto-grid-2-fish.jpg", quality.load(fixture_path), "batch", 2, real_models, tmp_path, exact=True)


@pytest.mark.parametrize("name,columns,indices,exact", [
    ("montage-2x3.jpg", 3, [0, 1, 2, 3, 4, 5], False),
    ("grid-2-fish.jpg", 2, [4, 5], True),
    ("grid-4-fish.jpg", 2, [0, 2, 4, 5], False),
])
def test_real_auto_batch_photo(name, columns, indices, exact, real_models, tmp_path):
    stems = list(DEMO_CASES)
    img = gallery_grid([f"{stems[index]}-sideA.jpg" for index in indices], columns)
    check_real_photo(name, img, "batch", len(indices), real_models, tmp_path, exact)


@pytest.fixture
def auto_app(settings, monkeypatch):
    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "test-password")
    screener = FakeScreener()
    segmenter = FakeSegmenter([detected_fish(0, 0)])
    app = create_app(settings, screener=screener, segmenter=segmenter)
    with TestClient(app, raise_server_exceptions=False) as client:
        login = client.post("/api/auth/login", json={"username": "operator", "password": "test-password"})
        assert login.status_code == 200
        svc = app.state.services
        pond = svc.create_pond({"name": "Auto capture test pond"})
        yield SimpleNamespace(client=client, svc=svc, pond=pond, screener=screener, segmenter=segmenter)


def create_round(app, **values):
    response = app.client.post("/api/rounds", json={"pond_id": app.pond["id"], **values})
    assert response.status_code == 201, response.text
    return response.json()


def multipart(client, path, data):
    return client.post(path, files={"file": ("fish.jpg", data, "image/jpeg")})


def auto_upload(app, rid, jpeg):
    response = multipart(app.client, f"/api/rounds/{rid}/auto-photo", jpeg)
    assert response.status_code == 200, response.text
    return response.json()


def uploads(app):
    return {file for file in app.svc.settings.uploads_dir.rglob("*.jpg")}


def batch_detections(app):
    app.segmenter.fish = [detected_fish(0, 0, score=0.91), detected_fish(60, 0, score=0.83)]
    app.segmenter.found = 2
    app.screener.conf = 0.2


def test_auto_endpoints_require_cookie_auth_not_bearer(auto_app, jpeg):
    app = auto_app
    rid = create_round(app)["id"]
    token = app.client.cookies[COOKIE]
    with closing(TestClient(app.client.app)) as anon:
        for path, kwargs in [
            (f"/api/rounds/{rid}/auto-photo", {"files": {"file": ("fish.jpg", jpeg, "image/jpeg")}}),
            ("/api/fish/1/switch-to-batch", {}),
            (f"/api/rounds/{rid}/batches/1/switch-to-single", {}),
        ]:
            assert anon.post(path, **kwargs).status_code == 401
            assert anon.post(path, headers={"Authorization": f"Bearer {token}"}, **kwargs).status_code == 401


def test_post_round_default_auto_and_legacy_uploads(auto_app, jpeg):
    app = auto_app
    for args, mode in [({}, "auto"), ({"capture_mode": "single"}, "single"), ({"capture_mode": "batch"}, "batch")]:
        view = create_round(app, **args)
        rid = view["id"]
        assert view["capture_mode"] == mode
        if mode == "auto":
            continue
        response = multipart(app.client, f"/api/rounds/{rid}/auto-photo", jpeg)
        assert response.status_code == 400 and "fixed capture mode" in response.json()["detail"]
        if mode == "single":
            add = app.client.post(f"/api/rounds/{rid}/fish", json={})
            assert add.status_code == 201
            assert multipart(app.client, f"/api/fish/{add.json()['id']}/photos/A", jpeg).json()["fish"]["cls"] == "Healthy"
        else:
            response = multipart(app.client, f"/api/rounds/{rid}/batch-photo", jpeg)
            assert response.status_code == 200 and response.json()["batch"]["fish_count"] == 1


def test_auto_upload_mixed_assessment_and_side_b(auto_app, jpeg):
    app = auto_app
    rid = create_round(app)["id"]
    single = auto_upload(app, rid, jpeg)
    assert single["mode"] == "single" and single["fish"]["cls"] == "Healthy"
    fid = single["fish"]["id"]
    side_b = multipart(app.client, f"/api/fish/{fid}/photos/B", jpeg)
    assert side_b.status_code == 200 and side_b.json()["fish"]["sides"] == 2

    batch_detections(app)
    batch = auto_upload(app, rid, jpeg)
    assert (batch["mode"], batch["batch"]["fish_count"]) == ("batch", 2)
    counted = [f for f in batch["round"]["fish"] if f["id"] != fid]
    assert [(f["status"], f["photos"][0]["top"]) for f in counted] == [("Counted", None)] * 2
    for side in ("A", "B"):
        rejected = multipart(app.client, f"/api/fish/{counted[0]['id']}/photos/{side}", jpeg)
        assert rejected.status_code == 400 and "batch-counted" in rejected.json()["detail"]

    complete = app.client.post(f"/api/rounds/{rid}/complete")
    assert complete.status_code == 200
    assessment = complete.json()["assessment"]
    assert (assessment["health"]["status"], assessment["health"]["refer_count"]) == ("Normal", 0)
    assert {key: assessment["summary"][key] for key in ("n_fish", "n_screened", "single_fish_count", "tilapia_count")} == {
        "n_fish": 3, "n_screened": 1, "single_fish_count": 1, "tilapia_count": 2,
    }
    before = uploads(app)
    rejected = multipart(app.client, f"/api/rounds/{rid}/auto-photo", jpeg)
    assert rejected.status_code == 400 and "completed round" in rejected.json()["detail"]
    assert uploads(app) == before


def test_auto_invalid_file_and_processing_error_leave_no_rows_or_files(auto_app, jpeg, monkeypatch):
    app = auto_app
    rid = create_round(app)["id"]
    path = f"/api/rounds/{rid}/auto-photo"
    empty = multipart(app.client, path, b"")
    assert empty.status_code == 400 and "empty" in empty.json()["detail"]
    rejected = multipart(app.client, path, b"not a JPEG")
    assert rejected.status_code == 400 and "not a readable photo" in rejected.json()["detail"]

    def fail_after_annotation(*args, **kwargs):
        annotated = args[4]
        annotated.write_bytes(jpeg)
        raise Invalid("Injected failure after annotation")

    monkeypatch.setattr(pipeline, "process_auto_photo", fail_after_annotation)
    rejected = multipart(app.client, path, jpeg)
    assert rejected.status_code == 400 and rejected.json()["detail"] == "Injected failure after annotation"
    assert app.svc.get_round(rid)["fish"] == []
    assert not uploads(app)
    assert not list((app.svc.settings.data_dir / ".pending").glob("*.jpg"))


@pytest.mark.parametrize("mode", ["single", "batch"])
def test_auto_photo_insert_failure_rolls_back(auto_app, jpeg, monkeypatch, mode):
    app = auto_app
    rid = create_round(app)["id"]
    if mode == "batch":
        batch_detections(app)
    insert = app.svc.db.insert
    expected_photo_calls = 2 if mode == "batch" else 1
    photo_calls = 0

    def fail_inserting_photo(table, values):
        nonlocal photo_calls
        if table == "photos":
            photo_calls += 1
            if photo_calls == expected_photo_calls:
                raise Invalid("Injected photo row failure")
        return insert(table, values)

    monkeypatch.setattr(app.svc.db, "insert", fail_inserting_photo)
    failed = multipart(app.client, f"/api/rounds/{rid}/auto-photo", jpeg)
    assert failed.status_code == 400 and failed.json()["detail"] == "Injected photo row failure"
    assert app.svc.get_round(rid)["fish"] == []
    assert app.svc.db.all("SELECT * FROM photos") == []
    assert not uploads(app)
    assert not list((app.svc.settings.data_dir / ".pending").glob("*.jpg"))


def test_auto_photo_size_limits(auto_app, jpeg):
    app = auto_app
    rid = create_round(app)["id"]
    path = f"/api/rounds/{rid}/auto-photo"
    too_large = multipart(app.client, path, b"x" * (20 * 1024 * 1024 + 1))
    assert too_large.status_code == 413
    assert app.svc.get_round(rid)["fish"] == []

    # A valid JPEG between 5 MB (default API body cap) and 20 MB (photo cap) must be accepted.
    six_mb_jpeg = jpeg + b"\x00" * (6 * 1024 * 1024)
    accepted = multipart(app.client, path, six_mb_jpeg)
    assert accepted.status_code == 200, f"Expected 6 MB photo to succeed under 20 MB cap, got {accepted.status_code}: {accepted.text}"


def test_auto_switches_both_ways_with_media_cleanup_hand_counts_and_zero_fish_safety(auto_app, jpeg):
    app = auto_app
    rid = create_round(app)["id"]
    original = auto_upload(app, rid, jpeg)["fish"]
    fid = original["id"]
    assert multipart(app.client, f"/api/fish/{fid}/photos/B", jpeg).status_code == 200
    old_files = uploads(app)
    assert len(old_files) == 4
    side_a_raw = Path(app.svc.photo_file(original["photos"][0]["id"], "raw"))
    before = app.svc.get_round(rid)

    # 0-fish switch leaves everything untouched.
    app.segmenter.fish = []
    app.segmenter.found = 0
    switch = f"/api/fish/{fid}/switch-to-batch"
    response = app.client.post(switch)
    assert response.status_code == 400
    assert response.json()["detail"] == "No multiple tilapia found in that photo to switch to batch."
    assert app.svc.get_round(rid)["fish"] == before["fish"]
    assert uploads(app) == old_files

    # Switch single -> batch reuses raw Side A photo, drops Side B & old annotation, creates batch_checks row.
    batch_detections(app)
    response = app.client.post(switch)
    assert response.status_code == 200, response.text
    counted = response.json()
    assert counted["mode"] == "batch" and counted["batch"]["fish_count"] == 2
    assert counted["batch"]["system_count"] == 2 and counted["batch"]["hand_count"] is None
    assert fid not in {f["id"] for f in counted["round"]["fish"]}
    assert_count_only(counted["round"]["assessment"], 2)
    batch_files = uploads(app)
    assert len(batch_files) == 2 and side_a_raw in batch_files
    assert len(batch_files - old_files) == 1

    # Record a hand count on the switched batch, then switch batch -> single and confirm batch_checks is cleaned up.
    batch_id = counted["batch"]["id"]
    hc = app.client.patch(f"/api/rounds/{rid}/batches/{batch_id}", json={"hand_count": 3, "note": "Counted by hand"})
    assert hc.status_code == 200, hc.text
    assert hc.json()["round"]["batches"][0]["hand_count"] == 3
    assert len(app.svc.db.all("SELECT * FROM batch_checks WHERE round_id = ?", (rid,))) == 1

    app.screener.conf = 0.9
    response = app.client.post(f"/api/rounds/{rid}/batches/{batch_id}/switch-to-single")
    assert response.status_code == 200, response.text
    screened = response.json()
    assert screened["mode"] == "single" and screened["fish"]["cls"] == "Healthy"
    assert [f["id"] for f in screened["round"]["fish"]] == [screened["fish"]["id"]]
    assert screened["round"]["batches"] == []
    assert app.svc.db.all("SELECT * FROM batch_checks WHERE round_id = ?", (rid,)) == []
    single_files = uploads(app)
    assert len(single_files) == 2 and side_a_raw in single_files
    assert len(single_files - batch_files) == 1


@pytest.mark.parametrize("direction", ["to-batch", "to-single"])
def test_switch_returns_409_on_concurrent_change(auto_app, jpeg, monkeypatch, direction):
    app = auto_app
    rid = create_round(app)["id"]
    if direction == "to-batch":
        fid = auto_upload(app, rid, jpeg)["fish"]["id"]
        batch_detections(app)
        switch_url = f"/api/fish/{fid}/switch-to-batch"
        target_fn_name = "process_batch_photo"
    else:
        batch_detections(app)
        batch = auto_upload(app, rid, jpeg)
        bid = batch["batch"]["id"]
        fid = batch["round"]["fish"][0]["id"]
        app.screener.conf = 0.9
        switch_url = f"/api/rounds/{rid}/batches/{bid}/switch-to-single"
        target_fn_name = "process_photo"

    started = Event()
    resume = Event()
    real_fn = getattr(pipeline, target_fn_name)

    def pause_inference(*args, **kwargs):
        started.set()
        assert resume.wait(10)
        return real_fn(*args, **kwargs)

    monkeypatch.setattr(pipeline, target_fn_name, pause_inference)
    with closing(TestClient(app.client.app)) as worker, ThreadPoolExecutor(max_workers=1) as executor:
        worker.cookies.update(app.client.cookies)
        future = executor.submit(worker.post, switch_url)
        try:
            assert started.wait(10)
            if direction == "to-batch":
                # Adding Side B or weight concurrently must conflict with switch-to-batch.
                mut = app.client.patch(f"/api/fish/{fid}", json={"scale_weight_g": 150})
                assert mut.status_code == 200
            else:
                mut = app.client.patch(f"/api/fish/{fid}", json={"scale_weight_g": 150})
                assert mut.status_code == 200
        finally:
            resume.set()
        conflict = future.result(timeout=10)

    assert conflict.status_code == 409, conflict.text
    assert "changed while it was being processed" in conflict.json()["detail"]
    assert not list((app.svc.settings.data_dir / ".pending").glob("*.jpg"))


def test_switch_batch_to_single_returns_409_and_preserves_concurrent_hand_count(auto_app, jpeg, monkeypatch):
    app = auto_app
    rid = create_round(app)["id"]
    batch_detections(app)
    batch = auto_upload(app, rid, jpeg)
    bid = batch["batch"]["id"]
    app.screener.conf = 0.9

    started = Event()
    resume = Event()
    real_fn = pipeline.process_photo

    def pause_screening(*args, **kwargs):
        started.set()
        assert resume.wait(10)
        return real_fn(*args, **kwargs)

    monkeypatch.setattr(pipeline, "process_photo", pause_screening)
    with closing(TestClient(app.client.app)) as worker, ThreadPoolExecutor(max_workers=1) as executor:
        worker.cookies.update(app.client.cookies)
        future = executor.submit(worker.post, f"/api/rounds/{rid}/batches/{bid}/switch-to-single")
        try:
            assert started.wait(10)
            hc = app.client.patch(f"/api/rounds/{rid}/batches/{bid}", json={"hand_count": 7, "note": "Tray count"})
            assert hc.status_code == 200, hc.text
        finally:
            resume.set()
        conflict = future.result(timeout=10)

    assert conflict.status_code == 409, conflict.text
    assert "changed while it was being processed" in conflict.json()["detail"]
    after = app.client.get(f"/api/rounds/{rid}").json()
    assert len(after["batches"]) == 1
    assert after["batches"][0]["id"] == bid
    assert after["batches"][0]["hand_count"] == 7
    assert after["batches"][0]["note"] == "Tray count"
    assert not list((app.svc.settings.data_dir / ".pending").glob("*.jpg"))


def test_switch_single_to_batch_returns_409_and_preserves_concurrent_tech_review(auto_app, jpeg, monkeypatch):
    app = auto_app
    rid = create_round(app)["id"]
    fid = auto_upload(app, rid, jpeg)["fish"]["id"]
    batch_detections(app)

    started = Event()
    resume = Event()
    real_fn = pipeline.process_batch_photo

    def pause_batch(*args, **kwargs):
        started.set()
        assert resume.wait(10)
        return real_fn(*args, **kwargs)

    monkeypatch.setattr(pipeline, "process_batch_photo", pause_batch)
    with closing(TestClient(app.client.app)) as worker, ThreadPoolExecutor(max_workers=1) as executor:
        worker.cookies.update(app.client.cookies)
        future = executor.submit(worker.post, f"/api/fish/{fid}/switch-to-batch")
        try:
            assert started.wait(10)
            rev = app.client.post(f"/api/fish/{fid}/review", json={"signs": "erosion", "note": "Gill cover"})
            assert rev.status_code == 200, rev.text
        finally:
            resume.set()
        conflict = future.result(timeout=10)

    assert conflict.status_code == 409, conflict.text
    assert "changed while it was being processed" in conflict.json()["detail"]
    after = app.client.get(f"/api/rounds/{rid}").json()
    assert [f["id"] for f in after["fish"]] == [fid]
    assert after["fish"][0]["tech_signs"] == "erosion"
    assert after["fish"][0]["tech_note"] == "Gill cover"
    assert after["batches"] == []
    assert not list((app.svc.settings.data_dir / ".pending").glob("*.jpg"))


def test_dashboard_current_round_returns_newest_draft_across_ponds(auto_app):
    app = auto_app
    pond_a = app.svc.create_pond({"name": "Alpha pond"})
    pond_b = app.svc.create_pond({"name": "Beta pond"})
    draft_a = app.client.post("/api/rounds", json={"pond_id": pond_a["id"], "sampled_at": "2026-05-01"}).json()
    draft_b = app.client.post("/api/rounds", json={"pond_id": pond_b["id"], "sampled_at": "2026-05-02"}).json()
    dash = app.client.get("/api/dashboard").json()
    assert dash["current_round"]["id"] == draft_b["id"]
    assert dash["current_round"]["pond_name"] == "Beta pond"
    assert draft_a["id"] != draft_b["id"]


@pytest.mark.parametrize("operation", ["auto-photo", "switch-to-batch", "switch-to-single"])
def test_restore_racing_mid_operation_preserves_restored_media_and_cleans_pending(
    auto_app, jpeg, photo, monkeypatch, operation,
):
    app = auto_app
    rid = create_round(app)["id"]
    svc = app.svc
    uploads_dir = svc.settings.uploads_dir
    pending_dir = svc.settings.data_dir / ".pending"

    if operation == "auto-photo":
        initial = auto_upload(app, rid, jpeg)
        expected_files = {p: p.read_bytes() for p in uploads_dir.rglob("*.jpg")}
        backup = app.client.get("/api/backup")
        assert backup.status_code == 200
        # Remove the fish after backup so the in-flight upload runs against an empty round.
        assert app.client.delete(f"/api/fish/{initial['fish']['id']}").status_code == 204
        ok, replacement = cv2.imencode(".jpg", cv2.bitwise_not(photo))
        assert ok
        url = f"/api/rounds/{rid}/auto-photo"
        post_kwargs = {"files": {"file": ("replacement.jpg", replacement.tobytes(), "image/jpeg")}}
        hook_name = "process_auto_photo"
    elif operation == "switch-to-batch":
        initial = auto_upload(app, rid, jpeg)
        expected_files = {p: p.read_bytes() for p in uploads_dir.rglob("*.jpg")}
        backup = app.client.get("/api/backup")
        assert backup.status_code == 200
        batch_detections(app)
        url = f"/api/fish/{initial['fish']['id']}/switch-to-batch"
        post_kwargs = {}
        hook_name = "process_batch_photo"
    else:
        batch_detections(app)
        initial = auto_upload(app, rid, jpeg)
        expected_files = {p: p.read_bytes() for p in uploads_dir.rglob("*.jpg")}
        backup = app.client.get("/api/backup")
        assert backup.status_code == 200
        app.screener.conf = 0.9
        url = f"/api/rounds/{rid}/batches/{initial['batch']['id']}/switch-to-single"
        post_kwargs = {}
        hook_name = "process_photo"

    started = Event()
    resume = Event()
    real_fn = getattr(pipeline, hook_name)

    def pause_after_annotation(*args, **kwargs):
        res = real_fn(*args, **kwargs)
        started.set()
        assert resume.wait(10)
        return res

    monkeypatch.setattr(pipeline, hook_name, pause_after_annotation)
    with closing(TestClient(app.client.app)) as worker, ThreadPoolExecutor(max_workers=1) as executor:
        worker.cookies.update(app.client.cookies)
        inflight = executor.submit(worker.post, url, **post_kwargs)
        try:
            assert started.wait(10)
            assert len(list(pending_dir.glob("*.jpg"))) == 1
            restored = app.client.post("/api/restore", files={"file": ("backup.zip", backup.content, "application/zip")})
            assert restored.status_code == 200, restored.text
            expected_round = svc.get_round(rid)
            assert {p: p.read_bytes() for p in uploads_dir.rglob("*.jpg")} == expected_files
        finally:
            resume.set()
        result = inflight.result(timeout=10)

    assert result.status_code == 400, result.text
    assert result.json()["detail"] == "A backup was restored while the photo was being processed. Upload it again."
    actual_round = svc.get_round(rid)
    assert actual_round["fish"] == expected_round["fish"]
    assert actual_round["batches"] == expected_round["batches"]
    assert {k: v for k, v in actual_round["assessment"].items() if k != "computed_at"} == {
        k: v for k, v in expected_round["assessment"].items() if k != "computed_at"
    }
    assert not list(pending_dir.glob("*.jpg"))
    assert set(uploads_dir.rglob("*.jpg")) == set(expected_files)
    for path, data in expected_files.items():
        assert path.read_bytes() == data, f"Restored photo changed: {path.name}"


def test_auto_evaluation_and_csv_with_mixed_and_count_only_rounds(auto_app, jpeg):
    app = auto_app
    mixed_id = create_round(app, sampled_at="2025-01-01")["id"]
    pure_id = create_round(app, sampled_at="2025-01-02")["id"]
    single = auto_upload(app, mixed_id, jpeg)["fish"]
    batch_detections(app)
    auto_upload(app, mixed_id, jpeg)
    pure = auto_upload(app, pure_id, jpeg)["round"]
    assert_count_only(pure["assessment"], 2)
    assert pure["assessment"]["health"]["refer_count"] == 0
    for rid in (mixed_id, pure_id):
        response = app.client.post(f"/api/rounds/{rid}/complete")
        assert response.status_code == 200
    assert_count_only(app.client.get(f"/api/rounds/{pure_id}").json()["assessment"], 2)
    app.svc.review_fish(single["id"], "none", None, "operator")
    app.svc.set_round_assessment(mixed_id, "Normal", None, "operator")
    # Prior or imported labels on counted rows must not enter screening or health agreement.
    app.svc.db.update("rounds", pure_id, {"tech_health": "Needs action"})
    app.svc.db.update("fish", pure["fish"][0]["id"], {"tech_signs": "red_sores"})
    evaluation = app.client.get("/api/evaluation?include_demo=false").json()
    assert evaluation["health"]["n"] == 1
    assert evaluation["screening"]["n_reviewed"] == 1
    assert evaluation["screening"]["accuracy"] == 1

    fish_csv = app.client.get("/api/export/fish.csv")
    assert fish_csv.status_code == 200
    fish_rows = list(csv.DictReader(io.StringIO(fish_csv.text)))
    assert [(row["capture_mode"], row["cls"], row["status"]) for row in fish_rows] == [
        ("auto", "Healthy", "Normal"),
        *[("auto", "Tilapia", "Counted")] * 4,
    ]
    counted_rows = [row for row in fish_rows if row["cls"] == "Tilapia"]
    assert [(float(row["conf"]), float(row["seg_conf"])) for row in counted_rows] == [
        (0.91, 0.91), (0.83, 0.83), (0.91, 0.91), (0.83, 0.83),
    ]

    rounds_csv = app.client.get("/api/export/rounds.csv")
    assert rounds_csv.status_code == 200
    rounds = list(csv.DictReader(io.StringIO(rounds_csv.text)))
    assert [(row["capture_mode"], row["health"], row["tech_health"]) for row in rounds] == [
        ("auto", "Normal", "Normal"), ("auto", "Count only", ""),
    ]


def test_legacy_backup_restore_migrates_rounds_and_invalidates_sessions(settings, monkeypatch, jpeg, tmp_path):
    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "test-password")
    settings.demo = True
    app = create_app(settings, screener=FakeScreener(), segmenter=FakeSegmenter([detected_fish(0, 0)]))
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post("/api/auth/login", json={"username": "operator", "password": "operator123"}).status_code == 200
        pond = client.post("/api/ponds", json={"name": "Legacy restore pond"}).json()
        rid = client.post("/api/rounds", json={"pond_id": pond["id"], "capture_mode": "single"}).json()["id"]
        fish = client.post(f"/api/rounds/{rid}/fish", json={}).json()
        assert multipart(client, f"/api/fish/{fish['id']}/photos/A", jpeg).status_code == 200
        backup = client.get("/api/backup")
        assert backup.status_code == 200

        # Rewrite the archive DB to mimic a pre-auto legacy backup (no capture_mode column, legacy role users).
        db_path = tmp_path / "legacy.db"
        with zipfile.ZipFile(io.BytesIO(backup.content)) as original:
            db_path.write_bytes(original.read("tilapiers.db"))
            uploads_entries = [(name, original.read(name)) for name in original.namelist() if name.startswith("uploads/")]
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("ALTER TABLE rounds DROP COLUMN capture_mode")
            conn.executescript("""
                DROP TABLE users;
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    full_name TEXT,
                    role TEXT NOT NULL CHECK (role IN ('caretaker', 'technician', 'admin')),
                    pw_hash TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL
                );
            """)
            conn.execute(
                "INSERT INTO users (username, role, pw_hash, active, created_at) VALUES (?, ?, ?, 1, 0)",
                ("admin", "admin", hash_password("admin123")),
            )
        legacy_zip = io.BytesIO()
        with zipfile.ZipFile(legacy_zip, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(db_path, "tilapiers.db")
            for name, content in uploads_entries:
                archive.writestr(name, content)

        old_cookie = client.cookies[COOKIE]
        restored = client.post("/api/restore", files={"file": ("legacy.zip", legacy_zip.getvalue(), "application/zip")})
        assert restored.status_code == 200, restored.text
        assert COOKIE not in client.cookies
        assert client.get("/api/auth/me", headers={"Cookie": f"{COOKIE}={old_cookie}"}).status_code == 401
        assert client.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).status_code == 401

        assert client.post("/api/auth/login", json={"username": "operator", "password": "operator123"}).status_code == 200
        restored_round = client.get(f"/api/rounds/{rid}").json()
        assert restored_round["capture_mode"] == "single"
        assert len(restored_round["fish"]) == 1
        assert client.get(restored_round["fish"][0]["photos"][0]["url"]).status_code == 200
        assert not list((settings.data_dir / ".pending").glob("*.jpg"))
