import asyncio
import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from tilapiers.vision import pipeline


def test_auto_capture_without_detections_returns_retake_tips(capture_client, capture_url, photo_upload):
    svc = capture_client.app.state.services
    svc.segmenter.fish.clear()
    svc.screener.conf = 0
    response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert response.status_code == 200
    result = response.json()
    assert result["detected_mode"] == "none"
    assert result["capture_id"] is result["fish"] is result["photo"] is result["batch"] is None
    assert result["tips"] and any("No tilapia detected" in reason for reason in result["reasons"])
    assert result["round"]["fish"] == []
    assert not list(svc.settings.uploads_dir.rglob("*.jpg"))


def test_auto_round_accepts_single_and_group_photos_with_independent_numbering(
    capture_client, capture_url, photo_upload,
):
    svc = capture_client.app.state.services
    group = svc.segmenter.fish
    svc.segmenter.fish = group[:1]
    response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert response.status_code == 200
    single = response.json()
    assert (single["detected_mode"], single["forced"]) == ("single", False)
    assert (single["fish"]["code"], single["photo"]["side"], single["fish"]["sides"]) == ("F01", "A", 1)

    fish_url = f"/api/fish/{single['fish']['id']}"
    svc.screener.conf = 0.96
    response = capture_client.post(f"{fish_url}/photos/B", files=photo_upload)
    assert response.status_code == 200
    fish = response.json()["fish"]
    assert (fish["sides"], fish["cls"], fish["conf"], fish["status"]) == (2, "Skin erosion", 0.96, "Needs action")
    restored = capture_client.get(capture_url).json()
    assert {p["side"] for p in restored["fish"][0]["photos"]} == {"A", "B"}
    reroute = capture_client.post(f"{capture_url}/capture/{single['capture_id']}/reroute", json={"mode": "batch"})
    assert reroute.status_code == 409
    after = capture_client.get(capture_url).json()
    assert after["fish"] == restored["fish"]
    assert after["batches"] == []

    svc.segmenter.fish = group
    response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert response.status_code == 200
    result = response.json()
    assert (result["detected_mode"], result["forced"]) == ("batch", False)
    assert [f["code"] for f in result["round"]["fish"]] == ["F01", "B1-01", "B1-02"]
    assert result["batch"]["system_count"] == 2
    assert result["batch"]["hand_count"] is None
    assert all(result["inference_ms"][key] >= 0 for key in ("segment", "screen", "total"))
    assert result["inference_ms"]["total"] > 0
    assert [f["seg_conf"] for f in result["batch"]["fish"]] == [0.95, 0.82]
    assert svc.db.all("SELECT batch_id, system_count FROM batch_checks") == [
        {"batch_id": result["capture_id"], "system_count": 2},
    ]
    second = capture_client.post(f"{capture_url}/fish", json={})
    assert second.status_code == 201 and second.json()["code"] == "F02"
    assert capture_client.delete(fish_url).status_code == 204
    third = capture_client.post(f"{capture_url}/fish", json={})
    assert third.status_code == 201 and third.json()["code"] == "F03"


@pytest.mark.parametrize(("forced", "n", "mode"), [("single", 2, "single"), ("batch", 1, "batch")])
def test_force_mode_overrides_the_detection_count(capture_client, capture_url, photo_upload, forced, n, mode):
    segmenter = capture_client.app.state.services.segmenter
    segmenter.fish = segmenter.fish[:n]
    response = capture_client.post(f"{capture_url}/capture", files=photo_upload, data={"force_mode": forced})
    assert response.status_code == 200
    result = response.json()
    assert result["forced"] is True and result["detected_mode"] == mode
    [fish] = result["round"]["fish"]
    assert fish["code"] == ("F01" if mode == "single" else "B1-01")


def test_reroute_replaces_capture_rows_and_reuses_the_raw_photo(capture_client, capture_url, photo_upload):
    upload = capture_client.post(f"{capture_url}/capture", files=photo_upload, data={"force_mode": "single"})
    assert upload.status_code == 200
    original = upload.json()
    cid = original["capture_id"]
    original_media = capture_client.get(original["photo"]["url"])
    assert original_media.status_code == 200
    raw = original_media.content
    path = f"{capture_url}/capture/{cid}/reroute"
    response = capture_client.post(path, json={"mode": "batch"})
    assert response.status_code == 200
    group = response.json()
    assert (group["capture_id"], group["detected_mode"]) == (cid, "batch")
    assert [f["code"] for f in group["round"]["fish"]] == ["B1-01", "B1-02"]
    assert capture_client.get(group["batch"]["raw_url"]).content == raw
    assert capture_client.get(original["photo"]["url"]).status_code == 404
    assert capture_client.patch(f"{capture_url}/batches/{cid}", json={"hand_count": 3}).status_code == 200

    response = capture_client.post(path, json={"mode": "single"})
    assert response.status_code == 200
    single = response.json()
    assert (single["capture_id"], single["detected_mode"], single["fish"]["code"]) == (cid, "single", "F01")
    assert single["round"]["batches"] == []
    assert capture_client.get(single["photo"]["url"]).content == raw
    assert capture_client.get(group["batch"]["annotated_url"]).status_code == 404
    assert capture_client.app.state.services.db.all("SELECT * FROM batch_checks") == []


def test_reroute_rolls_back_if_reprocessing_cannot_write(capture_client, capture_url, photo_upload):
    upload = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert upload.status_code == 200
    batch = upload.json()["batch"]
    cid = batch["id"]
    checked = capture_client.patch(f"{capture_url}/batches/{cid}", json={"hand_count": 6})
    assert checked.status_code == 200

    svc = capture_client.app.state.services
    fish = svc.db.all("SELECT * FROM fish ORDER BY id")
    photos = svc.db.all("SELECT * FROM photos ORDER BY id")
    checks = svc.db.all("SELECT * FROM batch_checks")
    assert len(fish) == len(photos) == 2
    assert len(checks) == 1 and checks[0]["hand_count"] == 6
    files = {p: p.read_bytes() for p in svc.settings.uploads_dir.rglob("*.jpg")}
    assert len(files) == 2 and any(p.name.endswith("_annotated.jpg") for p in files)
    svc.db.run("""
        CREATE TEMP TRIGGER fail_reroute_reprocess BEFORE UPDATE ON fish
        BEGIN
            SELECT RAISE(ABORT, 'reroute reprocess write failed');
        END
    """)

    with pytest.raises(sqlite3.IntegrityError, match="reroute reprocess write failed"):
        capture_client.post(f"{capture_url}/capture/{cid}/reroute", json={"mode": "single"})

    assert svc.db.all("SELECT * FROM fish ORDER BY id") == fish
    assert svc.db.all("SELECT * FROM photos ORDER BY id") == photos
    assert svc.db.all("SELECT * FROM batch_checks") == checks
    assert {p: p.read_bytes() for p in svc.settings.uploads_dir.rglob("*.jpg")} == files
    assert not list((svc.settings.data_dir / ".pending").glob("*.jpg"))


def test_reroute_rejects_a_stored_photo_outside_the_round(capture_client, capture_url, photo_upload, tmp_path, jpeg):
    response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert response.status_code == 200
    result = response.json()
    outside = tmp_path / "not-in-this-round.jpg"
    outside.write_bytes(jpeg)
    svc = capture_client.app.state.services
    svc.db.update("photos", result["round"]["fish"][0]["photos"][0]["id"], {"path": str(outside)})
    before = capture_client.get(capture_url).json()
    rejected = capture_client.post(f"{capture_url}/capture/{result['capture_id']}/reroute", json={"mode": "single"})
    assert rejected.status_code == 404
    assert outside.read_bytes() == jpeg
    after = capture_client.get(capture_url).json()
    assert after["fish"] == before["fish"]
    assert after["batches"] == before["batches"]


def test_capture_rejects_legacy_round_and_invalid_force(capture_client, capture_url, photo_upload):
    pond_id = capture_client.get(capture_url).json()["pond_id"]
    legacy = capture_client.post("/api/rounds", json={"pond_id": pond_id, "capture_mode": "single"})
    assert legacy.status_code == 201
    assert capture_client.post(f"/api/rounds/{legacy.json()['id']}/capture", files=photo_upload).status_code == 400
    assert capture_client.post(f"{capture_url}/capture", files=photo_upload, data={"force_mode": "other"}).status_code == 422


@pytest.mark.parametrize("kind", ["empty", "invalid", "excessive dimensions", "oversized upload"])
def test_capture_rejects_bad_files_without_saving_fish(capture_client, capture_url, kind):
    if kind == "excessive dimensions":
        raw = io.BytesIO()
        Image.new("1", (10_000, 5_001)).save(raw, format="PNG")
        data = raw.getvalue()
    elif kind == "oversized upload":
        data = b"x" * (20 * 1024 * 1024 + 1)
    else:
        data = b"" if kind == "empty" else b"not an image"
    response = capture_client.post(f"{capture_url}/capture", files={"file": ("upload.png", data, "image/png")})
    assert response.status_code == (413 if kind == "oversized upload" else 400)
    assert capture_client.get(capture_url).json()["fish"] == []


@pytest.mark.parametrize("action", ["complete", "delete", "restore", "capture changed"])
def test_inflight_screening_cannot_write_to_a_changed_round(
    capture_client, capture_url, photo_upload, monkeypatch, action,
):
    client = capture_client
    svc = client.app.state.services
    upload_url = f"{capture_url}/capture"
    kwargs = {"files": photo_upload}
    if action == "capture changed":
        original = client.post(upload_url, files=photo_upload, data={"force_mode": "single"})
        assert original.status_code == 200
        upload_url += f"/{original.json()['capture_id']}/reroute"
        kwargs = {"json": {"mode": "batch"}}
    baseline = client.get("/api/backup").content
    screening = Event()
    resume = Event()
    process = pipeline.process_capture

    def pause_inference(*args, **kwargs):
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        screening.set()
        assert resume.wait(10)
        return process(*args, **kwargs)

    monkeypatch.setattr(pipeline, "process_capture", pause_inference)
    with closing(TestClient(client.app)) as uploader, ThreadPoolExecutor(max_workers=1) as executor:
        uploader.cookies.update(client.cookies)
        pending = executor.submit(uploader.post, upload_url, **kwargs)
        try:
            assert screening.wait(10)
            if action == "complete":
                assert client.post(f"{capture_url}/complete").status_code == 200
            elif action == "delete":
                assert client.delete(capture_url).status_code == 204
            elif action == "restore":
                assert client.post("/api/restore", files={"file": ("backup.zip", baseline, "application/zip")}).status_code == 200
            else:
                assert client.delete(f"/api/fish/{original.json()['fish']['id']}").status_code == 204
            media_after_action = {p: p.read_bytes() for p in svc.settings.uploads_dir.rglob("*.jpg")}
        finally:
            resume.set()
        rejected = pending.result(timeout=10)

    assert rejected.status_code == (409 if action == "capture changed" else 400), rejected.text
    assert svc.db.all("SELECT * FROM fish") == []
    assert svc.db.all("SELECT * FROM batch_checks") == []
    media = {p: p.read_bytes() for p in svc.settings.uploads_dir.rglob("*.jpg")}
    assert media == (media_after_action if action == "capture changed" else {})
    assert not list((svc.settings.data_dir / ".pending").glob("*.jpg"))
