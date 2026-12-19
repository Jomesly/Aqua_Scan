import cv2
import numpy as np
import pytest
from fakes import FakeScreener, FakeSegmenter, detected_fish
from fastapi.testclient import TestClient


@pytest.fixture
def settings(tmp_path):
    from tilapiers.config import Settings

    return Settings.from_env(data_dir=tmp_path / "data", demo=False, secret_key="test-secret",
                             yolo_weights=None, seg_weights=None)


@pytest.fixture
def photo():
    return np.full((240, 360, 3), 120, dtype=np.uint8)


@pytest.fixture
def jpeg(photo):
    ok, data = cv2.imencode(".jpg", photo)
    assert ok
    return data.tobytes()


@pytest.fixture
def capture_client(settings, monkeypatch):
    from tilapiers.main import create_app

    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "operator-test-password")
    segmenter = FakeSegmenter([detected_fish(30, 30, 70, 60), detected_fish(170, 100, 80, 60, score=0.82)])
    screener = FakeScreener("Skin erosion", box=[10, 10, 60, 40])
    with TestClient(create_app(settings, screener, segmenter)) as client:
        assert client.post("/api/auth/login", json={
            "username": "operator", "password": "operator-test-password",
        }).status_code == 200
        yield client


@pytest.fixture
def capture_url(capture_client):
    pond = capture_client.post("/api/ponds", json={"name": "Capture pond"})
    assert pond.status_code == 201
    round_ = capture_client.post("/api/rounds", json={"pond_id": pond.json()["id"]})
    assert round_.status_code == 201
    return f"/api/rounds/{round_.json()['id']}"


@pytest.fixture
def photo_upload(jpeg):
    return {"file": ("capture.jpg", jpeg, "image/jpeg")}
