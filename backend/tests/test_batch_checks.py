import pytest
from fakes import detected_fish


@pytest.fixture
def checked_batch(capture_client, capture_url, photo_upload):
    response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert response.status_code == 200
    data = response.json()
    assert data["detected_mode"] == "batch" and data["batch"]["fish_count"] == 2
    return data


def test_completed_round_reads_live_hand_count(capture_client, capture_url, checked_batch):
    batch = checked_batch["batch"]
    path = f"{capture_url}/batches/{batch['id']}"
    draft = capture_client.patch(path, json={"hand_count": 0, "note": "First check"})
    assert draft.status_code == 200
    assert draft.json()["round"]["batches"][0]["hand_count"] == 0
    done = capture_client.post(f"{capture_url}/complete")
    assert done.status_code == 200
    updated = capture_client.patch(path, json={"hand_count": 3, "note": "Recounted"})
    assert updated.status_code == 200
    assert updated.json()["batch_check"]["system_count"] == 2
    result = capture_client.get(capture_url).json()
    assert result["status"] == "completed"
    assert result["assessment"] == done.json()["assessment"]
    [saved] = result["batches"]
    assert (saved["system_count"], saved["hand_count"], saved["note"]) == (2, 3, "Recounted")

    cleared = capture_client.patch(path, json={"hand_count": None, "note": None})
    assert cleared.status_code == 200
    assert cleared.json()["round"]["batches"][0]["hand_count"] is None


def test_hand_count_only_patch_preserves_batch_note(capture_client, capture_url, checked_batch):
    batch = checked_batch["batch"]
    path = f"{capture_url}/batches/{batch['id']}"
    saved = capture_client.patch(path, json={"hand_count": 2, "note": "First check"})
    assert saved.status_code == 200

    updated = capture_client.patch(path, json={"hand_count": 6})
    assert updated.status_code == 200
    [batch] = capture_client.get(capture_url).json()["batches"]
    assert (batch["hand_count"], batch["note"]) == (6, "First check")


@pytest.mark.parametrize("value", [-1, 10001, 1.5, "two", True])
def test_invalid_hand_count_leaves_batch_unchanged(capture_client, capture_url, checked_batch, value):
    batch = checked_batch["batch"]
    rejected = capture_client.patch(f"{capture_url}/batches/{batch['id']}", json={"hand_count": value})
    assert rejected.status_code == 422
    assert capture_client.get(capture_url).json()["batches"][0]["hand_count"] is None


@pytest.mark.parametrize("batch_id", ["bad-id", "9999999999999"])
def test_unknown_batch_cannot_acquire_a_hand_count(capture_client, capture_url, batch_id):
    response = capture_client.patch(f"{capture_url}/batches/{batch_id}", json={"hand_count": 2})
    assert response.status_code == 404
    assert capture_client.app.state.services.db.all("SELECT * FROM batch_checks") == []


def test_evaluation_pairs_only_recorded_hand_counts(capture_client, capture_url, photo_upload):
    checks = {}
    for hand in (0, 2, 3, None):
        result = capture_client.post(f"{capture_url}/capture", files=photo_upload)
        assert result.status_code == 200
        batch = result.json()["batch"]
        if hand is not None:
            checks[batch["id"]] = hand
            response = capture_client.patch(f"{capture_url}/batches/{batch['id']}", json={"hand_count": hand})
            assert response.status_code == 200
    response = capture_client.get("/api/evaluation")
    assert response.status_code == 200
    data = response.json()
    [segmenter] = [m for m in data["deployed_models"] if m["role"] == "Batch identification & counting"]
    assert (segmenter["name"], segmenter["available"]) == ("fake segmenter", True)
    metrics = data["batch_counting"]
    rows = metrics.pop("rows")
    assert metrics == {"n_batches": 3, "mae": 1.0, "rmse": 1.291, "exact_match_rate": 0.3333, "mean_bias": 0.333}
    assert {row["batch_id"]: row["hand_count"] for row in rows} == checks
    assert sorted((row["n"], row["system_count"], row["diff"]) for row in rows) == [(1, 2, 2), (2, 2, 0), (3, 2, -1)]


def test_group_fish_cannot_be_deleted_individually_but_deleting_the_batch_removes_media_and_check(
        capture_client, capture_url, checked_batch):
    first, last = checked_batch["round"]["fish"]
    batch = checked_batch["batch"]
    svc = capture_client.app.state.services
    files = list(svc.settings.uploads_dir.rglob("*.jpg"))
    assert len(files) == 2 and all(p.is_file() for p in files)
    assert capture_client.patch(f"{capture_url}/batches/{batch['id']}", json={"hand_count": 2}).status_code == 200
    for fish in (first, last):
        rejected = capture_client.delete(f"/api/fish/{fish['id']}")
        assert rejected.status_code == 400
        assert "Delete the batch instead" in rejected.json()["detail"]
    remaining = capture_client.get(capture_url).json()["batches"][0]
    assert (remaining["fish_count"], remaining["system_count"], remaining["hand_count"]) == (2, 2, 2)
    assert all(p.is_file() for p in files)

    assert capture_client.delete(f"{capture_url}/batches/{batch['id']}").status_code == 200
    assert not any(p.exists() for p in files)
    assert svc.db.all("SELECT * FROM batch_checks") == []
    assert capture_client.get(capture_url).json()["batches"] == []


def test_default_counting_cutoff_excludes_a_fish_below_forty_five_percent(capture_client, capture_url, photo_upload):
    segmenter = capture_client.app.state.services.segmenter
    segmenter.fish.append(detected_fish(265, 35, 60, 60, score=0.44))

    response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert response.status_code == 200
    batch = response.json()["batch"]
    assert batch["system_count"] == 2
    assert [fish["seg_conf"] for fish in batch["fish"]] == [0.95, 0.82]


def test_default_counting_cutoff_counts_a_fish_at_sixty_percent(capture_client, capture_url, photo_upload):
    segmenter = capture_client.app.state.services.segmenter
    segmenter.fish.append(detected_fish(265, 35, 60, 60, score=0.60))

    response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
    assert response.status_code == 200
    batch = response.json()["batch"]
    assert batch["system_count"] == 3
    assert sorted(fish["seg_conf"] for fish in batch["fish"]) == [0.6, 0.82, 0.95]


def test_counting_cutoffs_are_validated_and_change_detection(capture_client, capture_url, photo_upload):
    path = "/api/thresholds"
    initial = capture_client.get(path).json()
    assert initial["values"]["batch_seg_conf"] == 0.45
    assert "batch_seg_conf" in initial["groups"]["counting"]
    for cutoff in (0.09, 0.96):
        rejected = capture_client.put(path, json={"values": {"batch_seg_conf": cutoff}})
        assert rejected.status_code == 400
    assert capture_client.get(path).json()["values"]["batch_seg_conf"] == 0.45

    for cutoff, mode in ((0.10, "batch"), (0.95, "single")):
        saved = capture_client.put(path, json={"values": {"batch_seg_conf": cutoff}})
        assert saved.status_code == 200
        assert capture_client.get(path).json()["values"]["batch_seg_conf"] == cutoff
        response = capture_client.post(f"{capture_url}/capture", files=photo_upload)
        assert response.status_code == 200
        assert response.json()["detected_mode"] == mode
