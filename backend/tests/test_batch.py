import asyncio
import io
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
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
from tilapiers.services import Invalid, NotFound, Services
from tilapiers.vision.pipeline import process_batch_photo


class FakeSegmenter:
    available = True

    def __init__(self, fish=(), found=None):
        self.fish = list(fish)
        self.found = len(self.fish) if found is None else found

    def predict(self, _img, conf):
        assert conf == 0.65
        return self.fish, self.found


def detected_fish(x, y, width=24, height=24, score=0.95):
    return {
        "box": [x, y, x + width, y + height],
        "seg_conf": score,
        "rect": (x, y, width, height),
        "mask": np.full((height, width), 255, dtype=np.uint8),
    }


class UnavailableScreener(FakeScreener):
    available = False

    def predict(self, *_args):
        pytest.fail("An unavailable screener should not be called")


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


def test_no_tilapia_explains_threshold_and_persists_no_fish(batch_service, batch_round, photo, jpeg, tmp_path):
    svc = batch_service
    annotated = tmp_path / "empty-annotation.jpg"
    result = process_batch_photo(photo, svc.thresholds(), svc.segmenter, svc.screener, annotated)
    assert result["ok"] and result["annotated"]
    assert cv2.imread(str(annotated)) is not None
    assert result["fish_count"] == 0
    assert any("No tilapia found" in reason and "65%" in reason for reason in result["reasons"])

    saved = svc.upload_batch_photo(batch_round["id"], jpeg)
    assert saved["batch"]["fish_count"] == 0
    assert saved["round"]["fish"] == []
    assert saved["round"]["batches"] == []


@pytest.mark.parametrize(("cls", "status", "counts"), [
    ("Healthy", "Healthy", (3, 0)),
    ("Red sores", "Flagged", (0, 3)),
])
def test_batch_stores_screened_fish_in_six_band_reading_order(batch_service, batch_round, jpeg, cls, status, counts):
    svc = batch_service
    svc.screener = FakeScreener(cls)
    later_band = detected_fish(0, 45)
    upper_right = detected_fish(110, 0)
    upper_left = detected_fish(30, 13)
    svc._segmenter = FakeSegmenter([later_band, upper_right, upper_left])
    uploaded = svc.upload_batch_photo(batch_round["id"], jpeg)
    batch, round_view = uploaded["batch"], uploaded["round"]

    assert batch["fish_count"] == 3
    assert (batch["healthy_count"], batch["flagged_count"]) == counts
    assert [f["box"] for f in batch["fish"]] == [[30, 13, 54, 37], [110, 0, 134, 24], [0, 45, 24, 69]]
    assert [f["code"] for f in round_view["fish"]] == ["B1-01", "B1-02", "B1-03"]
    assert round_view["batches"][0]["id"] == batch["id"]
    stored = [f["photos"][0] for f in round_view["fish"]]
    assert [(p["side"], p["batch"]["index"], p["batch"]["status"]) for p in stored] == [
        ("A", 1, status), ("A", 2, status), ("A", 3, status),
    ]
    for kind in ("raw", "annotated"):
        files = {svc.photo_file(p["id"], kind) for p in stored}
        assert len(files) == 1
        assert cv2.imread(files.pop()) is not None


def test_batch_discloses_pre_cap_count(batch_service, photo, tmp_path):
    fish = [detected_fish(x, y) for y in range(0, 200, 40) for x in range(0, 300, 30)]
    segmenter = FakeSegmenter(fish, found=61)
    result = process_batch_photo(photo, batch_service.thresholds(), segmenter, FakeScreener(), tmp_path / "cap.jpg")
    assert result["fish_count"] == len(result["fish"]) == 50
    assert "Showing the 50 clearest fish of 61 found." in result["reasons"]


def test_edge_fish_with_a_tiny_box_is_counted_without_screening(batch_service, photo, tmp_path):
    class MustNotScreen(FakeScreener):
        def predict(self, *_args):
            pytest.fail("A fish smaller than 16 px should not reach screening")

    tiny = detected_fish(0, 0, width=15, height=24)
    result = process_batch_photo(photo, batch_service.thresholds(), FakeSegmenter([tiny]),
                                 MustNotScreen(), tmp_path / "tiny.jpg")
    assert result["fish_count"] == 1
    assert result["fish"][0]["status"] == "Not screened"
    assert result["fish"][0]["cls"] is None
    assert any("too small" in reason for reason in result["reasons"])


def test_unavailable_screener_preserves_counts_and_explains_missing_screening(batch_service, photo, tmp_path):
    result = process_batch_photo(photo, batch_service.thresholds(), FakeSegmenter([detected_fish(0, 0)]),
                                 UnavailableScreener(), tmp_path / "unavailable.jpg")
    assert (result["fish_count"], result["healthy_count"], result["flagged_count"]) == (1, 0, 0)
    assert result["fish"][0]["status"] == "Not screened"
    assert any("Screening model unavailable" in reason for reason in result["reasons"])


def test_missing_detection_above_threshold_is_unscreened(batch_service, photo, tmp_path):
    result = process_batch_photo(photo, batch_service.thresholds(), FakeSegmenter([detected_fish(0, 0)]),
                                 FakeScreener(conf=0.1), tmp_path / "unscreened.jpg")
    assert result["fish"][0]["status"] == "Not screened"
    assert any("detection threshold" in reason for reason in result["reasons"])


def test_batch_upload_rejects_single_mode(batch_service, batch_round, jpeg):
    round_view = batch_service.create_round(batch_round["pond_id"], {}, "operator")
    assert round_view["capture_mode"] == "single"
    with pytest.raises(Invalid, match="takes single-fish photos"):
        batch_service.upload_batch_photo(round_view["id"], jpeg)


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
    single = client.post("/api/rounds", json={"pond_id": pond_id})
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
    for kind in ("raw", "annotated"):
        media = client.get(payload["batch"][f"{kind}_url"])
        assert media.status_code == 200 and media.headers["content-type"] == "image/jpeg"
    deleted = client.delete(f"{round_url}/batches/{payload['batch']['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["fish"] == deleted.json()["batches"] == []
    assert client.get(payload["batch"]["raw_url"]).status_code == 404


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
        screening.set()
        assert resume.wait(10), "Restore did not finish while screening was paused"
        return process_batch_photo(*args, **kwargs)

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
            restored = client.post("/api/restore", files={"file": ("backup.zip", backup.content, "application/zip")})
            assert restored.status_code == 200, restored.text
            expected_round = service.get_round(round_id)
            assert len(expected_round["fish"]) == int(archived_stamp is not None)
            assert {path: path.read_bytes() for path in uploads.rglob("*.jpg")} == expected_files
        finally:
            resume.set()
        result = upload.result(timeout=10)

    assert result.status_code == 400, result.text
    assert result.json()["detail"] == "A backup was restored while the photo was being screened. Upload it again."
    assert service.get_round(round_id) == expected_round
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
