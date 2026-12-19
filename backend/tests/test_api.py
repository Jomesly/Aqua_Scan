import asyncio
import csv
import io
import sqlite3
import struct
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import cv2
import httpx
import pytest
from fakes import FakeScreener
from fastapi.testclient import TestClient
from itsdangerous import URLSafeTimedSerializer
from synth import fish_photo

from tilapiers.auth import COOKIE, hash_password, verify_password
from tilapiers.db import Database
from tilapiers.main import create_app
from tilapiers.seed import seed_base


@pytest.fixture
def app_client(settings, monkeypatch):
    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "operator123")
    app = create_app(settings, screener=FakeScreener("Skin erosion", 0.8))
    with TestClient(app) as c:
        yield c


def login(c, user="operator", pw="operator123"):
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()


def test_operator_login_and_me_has_no_role(settings):
    settings.demo = True
    with TestClient(create_app(settings, screener=FakeScreener())) as client:
        system = client.get("/api/system")
        assert system.status_code == 200
        assert "segmentation" not in system.json()
        assert system.json()["demo_accounts"] == [{"username": "operator", "password": "operator123"}]
        user = login(client)
        assert user["username"] == "operator"
        assert user["full_name"] == "Operator"
        assert "role" not in user
        assert "pw_hash" not in user
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json() == user
        profile = client.patch("/api/profile", json={"full_name": "Pond Operator"})
        assert profile.status_code == 200
        assert profile.json() == {**user, "full_name": "Pond Operator"}
        dashboard = client.get("/api/dashboard")
        assert dashboard.status_code == 200
        assert "review_count" not in dashboard.json()


def test_bad_login_rejected(app_client):
    r = app_client.post("/api/auth/login", json={"username": "operator", "password": "nope"})
    assert r.status_code == 401


def test_anonymous_gets_401(app_client):
    assert app_client.get("/api/ponds").status_code == 401


@pytest.mark.parametrize(("method", "path", "kwargs"), [
    ("GET", "/api/rounds", {}),
    ("POST", "/api/rounds/1/capture", {"files": {"file": ("a.jpg", b"photo", "image/jpeg")}}),
    ("POST", "/api/rounds/1/capture/123/reroute", {"json": {"mode": "batch"}}),
    ("PATCH", "/api/rounds/1/batches/123", {"json": {"hand_count": 2}}),
    ("PUT", "/api/thresholds", {"json": {"values": {"target_weight_g": 350}}}),
    ("POST", "/api/restore", {"files": {"file": ("b.zip", b"backup", "application/zip")}}),
    ("PUT", "/api/content/faqs", {"json": {"title": "FAQ", "body_md": "Updated FAQ"}}),
    ("POST", "/api/ponds", {"json": {"name": "Protected pond"}}),
    ("POST", "/api/weight-model/reset", {}),
])
def test_unauthenticated_mutations_401(app_client, method, path, kwargs):
    response = app_client.request(method, path, **kwargs)
    assert response.status_code == 401, response.text


def test_anonymous_logout_is_idempotent(app_client):
    operator = login(app_client)
    token = app_client.cookies[COOKIE]
    with closing(TestClient(app_client.app)) as anonymous:
        for _ in range(2):
            response = anonymous.post("/api/auth/logout")
            assert response.status_code == 200, response.text
            assert response.json() == {"ok": True}
    assert token == app_client.cookies[COOKIE]
    response = app_client.get("/api/auth/me")
    assert response.status_code == 200, response.text
    assert response.json() == operator


def test_operator_never_gets_403(app_client):
    login(app_client)
    pond = app_client.post("/api/ponds", json={"name": "Operator pond"})
    assert pond.status_code == 201, pond.text
    pond_id = pond.json()["id"]
    round_response = app_client.post("/api/rounds", json={"pond_id": pond_id})
    assert round_response.status_code == 201, round_response.text
    round_id = round_response.json()["id"]
    fish = app_client.post(f"/api/rounds/{round_id}/fish", json={})
    assert fish.status_code == 201, fish.text
    fish_id = fish.json()["id"]
    draft = app_client.post("/api/rounds", json={"pond_id": pond_id})
    assert draft.status_code == 201, draft.text
    draft_id = draft.json()["id"]
    draft_fish = app_client.post(f"/api/rounds/{draft_id}/fish", json={})
    assert draft_fish.status_code == 201, draft_fish.text
    draft_fish_id = draft_fish.json()["id"]
    jpg = cv2.imencode(".jpg", fish_photo())[1].tobytes()
    backup = app_client.get("/api/backup")
    assert backup.status_code == 200
    for method, path, kwargs, expected in [
        ("PATCH", f"/api/ponds/{pond_id}", {"json": {"name": "Renamed"}}, 200),
        ("PATCH", f"/api/rounds/{round_id}", {"json": {"notes": "Checked"}}, 200),
        ("PATCH", f"/api/fish/{fish_id}", {"json": {"scale_weight_g": 120}}, 200),
        ("POST", f"/api/fish/{fish_id}/photos/A", {"files": {"file": ("a.jpg", jpg, "image/jpeg")}}, 200),
        ("POST", f"/api/rounds/{round_id}/complete", {}, 200),
        ("POST", f"/api/fish/{fish_id}/review", {"json": {"signs": "erosion"}}, 200),
        ("POST", f"/api/rounds/{round_id}/assessment", {"json": {"tech_readiness": "Not Ready"}}, 200),
        ("PUT", "/api/thresholds", {"json": {"values": {"target_weight_g": 350}}}, 200),
        ("POST", "/api/weight-model/fit", {"json": {}}, 400),
        ("POST", "/api/weight-model/reset", {}, 200),
        ("GET", "/api/evaluation", {}, 200),
        ("GET", "/api/export/fish.csv", {}, 200),
        ("GET", "/api/export/rounds.csv", {}, 200),
        ("PUT", "/api/content/faqs", {"json": {"title": "FAQ", "body_md": "Updated FAQ"}}, 200),
        ("DELETE", f"/api/fish/{draft_fish_id}", {}, 204),
        ("DELETE", f"/api/rounds/{draft_id}", {}, 204),
        ("POST", "/api/restore", {"files": {"file": ("b.zip", backup.content, "application/zip")}}, 200),
    ]:
        response = app_client.request(method, path, **kwargs)
        assert response.status_code == expected, (method, path, response.status_code, response.text)


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/api/users"),
    ("POST", "/api/users"),
    ("PATCH", "/api/users/1"),
    ("GET", "/api/review/queue"),
])
def test_user_and_review_queue_routes_gone(app_client, method, path):
    login(app_client)
    response = app_client.request(method, path, json={} if method != "GET" else None)
    assert response.status_code in (404, 405), response.text


def test_operator_creates_pond(app_client):
    login(app_client)
    response = app_client.post("/api/ponds", json={"name": "New pond", "stocked_count": 100})
    assert response.status_code == 201, response.text
    pond = response.json()
    assert (pond["name"], pond["stocked_count"]) == ("New pond", 100)
    assert app_client.get("/api/ponds").json() == [pond]


def test_logout_revokes_token(app_client):
    login(app_client)
    token = app_client.cookies[COOKIE]
    assert app_client.post("/api/auth/logout").status_code == 200
    assert COOKIE not in app_client.cookies
    app_client.cookies.set(COOKIE, token)
    assert app_client.get("/api/auth/me").status_code == 401


def test_password_change_revokes_token(app_client):
    login(app_client)
    token = app_client.cookies[COOKIE]
    response = app_client.post("/api/profile/password", json={
        "current_password": "operator123", "new_password": "new-operator-password",
    })
    assert response.status_code == 200, response.text
    assert COOKIE not in app_client.cookies
    app_client.cookies.set(COOKIE, token)
    assert app_client.get("/api/auth/me").status_code == 401
    app_client.cookies.clear()
    assert login(app_client, pw="new-operator-password")["username"] == "operator"


def test_login_with_old_password_waits_for_in_progress_password_change(app_client, monkeypatch):
    client = app_client
    operator = login(client)
    service = client.app.state.services
    start_epoch = service.session_epoch(operator["id"])
    hashing = Event()
    resume = Event()
    login_attempted = Event()
    lock = service._auth_lock

    class ObservedAuthLock:
        def __enter__(self):
            if hashing.is_set():
                login_attempted.set()
            lock.acquire()

        def __exit__(self, *_exc):
            lock.release()

    def delayed_hash(password):
        hashing.set()
        assert resume.wait(10), "Concurrent login did not attempt to acquire the auth lock"
        return hash_password(password)

    monkeypatch.setattr(service, "_auth_lock", ObservedAuthLock())
    monkeypatch.setattr("tilapiers.auth.hash_password", delayed_hash)
    with ThreadPoolExecutor(max_workers=2) as executor:
        change = executor.submit(service.change_password, operator["id"], "operator123", "replacement-password")
        try:
            assert hashing.wait(10), "Password change did not reach hashing"
            login_result = executor.submit(service.login, "operator", "operator123")
            assert login_attempted.wait(10), "Login did not attempt to acquire the shared auth lock"
            assert not login_result.done()
        finally:
            resume.set()
        change.result(timeout=10)
        assert login_result.result(timeout=10) is None
    assert service.login("operator", "replacement-password") == (operator, start_epoch + 1)


def test_invalid_tokens_are_rejected(app_client, settings):
    user = login(app_client)
    token = app_client.cookies[COOKIE]
    serializer = URLSafeTimedSerializer(settings.secret_key, salt="tilapiers-session")
    app_client.cookies.clear()
    for invalid in (serializer.dumps({"uid": user["id"]}), token + "invalid"):
        app_client.cookies.set(COOKIE, invalid)
        assert app_client.get("/api/auth/me").status_code == 401


def test_authorization_header_cannot_replace_cookie(app_client):
    login(app_client)
    token = app_client.cookies[COOKIE]
    app_client.cookies.clear()
    response = app_client.get("/api/auth/me", headers={"Authorization": "Bearer " + token})
    assert response.status_code == 401


def test_deactivated_user_token_401(app_client):
    svc = app_client.app.state.services
    svc.create_user({"username": "caretaker", "password": "legacy-password"})
    login(app_client, "caretaker", "legacy-password")
    assert app_client.get("/api/auth/me").status_code == 200
    seed_base(svc, demo=True)
    assert app_client.get("/api/auth/me").status_code == 401


def test_export_fish_csv_round_filter(app_client):
    login(app_client)
    pond = app_client.post("/api/ponds", json={"name": "QA pond"}).json()
    for code in ("First fish", "Second fish"):
        round_response = app_client.post("/api/rounds", json={"pond_id": pond["id"]})
        assert round_response.status_code == 201
        round_id = round_response.json()["id"]
        fish_response = app_client.post(f"/api/rounds/{round_id}/fish", json={"code": code})
        assert fish_response.status_code == 201
    path = "/api/export/fish.csv"
    unfiltered = app_client.get(path)
    assert unfiltered.status_code == 200
    assert [row["code"] for row in csv.DictReader(io.StringIO(unfiltered.text))] == ["First fish", "Second fish"]
    filtered = app_client.get(path, params={"round_id": round_id})
    assert filtered.status_code == 200
    assert [(row["round_id"], row["code"]) for row in csv.DictReader(io.StringIO(filtered.text))] == [
        (str(round_id), "Second fish")
    ]
    assert app_client.get(path, params={"round_id": "invalid"}).status_code in (400, 422)


def test_full_round_flow(app_client):
    login(app_client)
    pond = app_client.post("/api/ponds", json={"name": "Pond A", "stocked_count": 500}).json()
    response = app_client.post("/api/rounds", json={
        "pond_id": pond["id"], "days_of_culture": 90, "board_mode": True,
    })
    assert response.status_code == 201
    rnd = response.json()
    assert rnd["board_mode"] is False
    db = app_client.app.state.services.db
    assert db.one("SELECT board_mode FROM rounds WHERE id = ?", (rnd["id"],)) == {"board_mode": 0}
    patched = app_client.patch(f"/api/rounds/{rnd['id']}", json={"board_mode": True, "notes": "Checked"})
    assert patched.status_code == 200 and patched.json()["board_mode"] is False
    fish = app_client.post(f"/api/rounds/{rnd['id']}/fish", json={}).json()
    jpg = cv2.imencode(".jpg", fish_photo())[1].tobytes()
    r = app_client.post(f"/api/fish/{fish['id']}/photos/A", files={"file": ("a.jpg", jpg, "image/jpeg")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["photo"]["ok"] and body["fish"]["cls"] == "Skin erosion"
    assert app_client.get(body["photo"]["annotated_url"]).status_code == 200
    assert body["fish"]["k"] is None
    measured = app_client.patch(f"/api/fish/{fish['id']}", json={"scale_weight_g": 120, "ruler_length_cm": 20})
    assert measured.status_code == 200
    assert measured.json()["k"] == 1.5
    done = app_client.post(f"/api/rounds/{rnd['id']}/complete").json()
    assert done["status"] == "completed"
    assert done["assessment"]["summary"]["avg_weight_g"] == 120
    assert done["assessment"]["health"]["status"] == "Needs action"
    r = app_client.post(f"/api/fish/{fish['id']}/review", json={"signs": "erosion", "note": "eye cloudy"})
    assert r.status_code == 200
    assert r.json()["reviewed_by"] == "operator"
    r = app_client.post(f"/api/rounds/{rnd['id']}/assessment",
                        json={"tech_health": "Needs action", "tech_readiness": "Not Ready"})
    assert r.status_code == 200
    assert r.json()["tech_by"] == "operator"
    ev = app_client.get("/api/evaluation").json()
    assert ev["health"]["n"] == 1 and ev["health"]["accuracy"] == 1.0


@pytest.mark.parametrize("extension", ["png", "pdf"])
def test_board_downloads_are_gone(app_client, extension):
    login(app_client)
    assert app_client.get(f"/api/board.{extension}").status_code == 404


def with_legacy_users(backup, tmp_path):
    db_path = tmp_path / "tilapiers.db"
    with zipfile.ZipFile(io.BytesIO(backup)) as archive:
        db_path.write_bytes(archive.read("tilapiers.db"))
    with closing(sqlite3.connect(db_path)) as conn, conn:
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
        conn.executemany(
            "INSERT INTO users (username, role, pw_hash, active, created_at) VALUES (?, ?, ?, 1, 0)",
            [(username, username, hash_password(f"{username}123"))
             for username in ("caretaker", "technician", "admin")],
        )
    legacy_backup = io.BytesIO()
    with zipfile.ZipFile(legacy_backup, "w") as archive:
        archive.write(db_path, "tilapiers.db")
    return legacy_backup.getvalue()


@pytest.mark.parametrize("legacy", [False, True], ids=["current", "legacy-demo"])
def test_backup_restore_round_trip(settings, monkeypatch, tmp_path, legacy):
    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "operator123")
    settings.demo = legacy
    with TestClient(create_app(settings, screener=FakeScreener())) as client:
        login(client)
        existing_names = [pond["name"] for pond in client.get("/api/ponds").json()]
        assert client.post("/api/ponds", json={"name": "Keep me"}).status_code == 201
        backup = client.get("/api/backup")
        assert backup.status_code == 200, backup.text
        blob = with_legacy_users(backup.content, tmp_path) if legacy else backup.content
        assert client.post("/api/ponds", json={"name": "After backup"}).status_code == 201
        token = client.cookies[COOKIE]
        response = client.post("/api/restore", files={"file": ("b.zip", blob, "application/zip")})
        assert response.status_code == 200, response.text
        assert COOKIE not in client.cookies
        assert client.get("/api/auth/me", headers={"Cookie": f"{COOKIE}={token}"}).status_code == 401
        assert login(client)["username"] == "operator"

        if legacy:
            admin = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
            assert admin.status_code == 401, admin.text

        names = [pond["name"] for pond in client.get("/api/ponds").json()]
        assert names == sorted([*existing_names, "Keep me"])


@pytest.mark.parametrize("backup_before_logout", [False, True], ids=["after-revocation", "before-revocation"])
def test_restore_revokes_current_cookie_and_keeps_old_cookie_revoked(app_client, backup_before_logout):
    client = app_client
    login(client)
    old_cookie = {"Cookie": f"{COOKIE}={client.cookies[COOKIE]}"}
    if backup_before_logout:
        backup = client.get("/api/backup")
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me", headers=old_cookie).status_code == 401

    operator = login(client)
    restore_cookie = {"Cookie": f"{COOKIE}={client.cookies[COOKIE]}"}
    if not backup_before_logout:
        backup = client.get("/api/backup")
    assert backup.status_code == 200, backup.text
    response = client.post("/api/restore", files={"file": ("backup.zip", backup.content, "application/zip")})
    assert response.status_code == 200, response.text
    assert any(header.startswith(f"{COOKIE}=") and "Max-Age=0" in header
               for header in response.headers.get_list("set-cookie"))
    assert COOKIE not in client.cookies
    for cookie in (old_cookie, restore_cookie):
        assert client.get("/api/auth/me", headers=cookie).status_code == 401
    assert login(client) == operator
    assert client.get("/api/auth/me").json() == operator


def test_pre_restore_password_cannot_issue_a_session_valid_after_restore(app_client, monkeypatch):
    client = app_client
    login(client)
    backup = client.get("/api/backup")
    assert backup.status_code == 200, backup.text
    live_password = "password-before-restore"
    changed = client.post("/api/profile/password", json={
        "current_password": "operator123", "new_password": live_password,
    })
    assert changed.status_code == 200, changed.text
    login(client, pw=live_password)
    service = client.app.state.services
    password_checked = Event()
    restore_attempted = Event()
    resume_login = Event()
    lock = service._auth_lock

    class ObservedAuthLock:
        def __enter__(self):
            if password_checked.is_set():
                restore_attempted.set()
            lock.acquire()

        def __exit__(self, *_exc):
            lock.release()

    def pause_after_verification(password, pw_hash):
        accepted = verify_password(password, pw_hash)
        if password == live_password and accepted:
            password_checked.set()
            assert resume_login.wait(10), "Restore did not reach the login race"
        return accepted

    monkeypatch.setattr(service, "_auth_lock", ObservedAuthLock())
    monkeypatch.setattr("tilapiers.auth.verify_password", pause_after_verification)
    with closing(TestClient(client.app)) as racing_client, ThreadPoolExecutor(max_workers=2) as executor:
        racing_login = executor.submit(racing_client.post, "/api/auth/login", json={
            "username": "operator", "password": live_password,
        })
        try:
            assert password_checked.wait(10), "Login did not verify the live password"
            restore = executor.submit(client.post, "/api/restore", files={
                "file": ("backup.zip", backup.content, "application/zip"),
            })
            restore.add_done_callback(lambda _future: restore_attempted.set())
            assert restore_attempted.wait(10), "Restore did not reach the database swap"
        finally:
            resume_login.set()
        restored = restore.result(timeout=10)
        assert restored.status_code == 200, restored.text
        result = racing_login.result(timeout=10)
        assert result.status_code == 200, result.text
        assert COOKIE in racing_client.cookies
        assert racing_client.get("/api/auth/me").status_code == 401
    assert login(client)["username"] == "operator"


@pytest.fixture
def restore_with_live_photos(app_client):
    client = app_client
    login(client)
    pond = client.post("/api/ponds", json={"name": "Restore regression pond"})
    assert pond.status_code == 201, pond.text
    created = client.post("/api/rounds", json={"pond_id": pond.json()["id"]})
    assert created.status_code == 201, created.text
    round_url = f"/api/rounds/{created.json()['id']}"
    fish = client.post(f"{round_url}/fish", json={})
    assert fish.status_code == 201, fish.text
    uploaded = {"file": ("fish.jpg", cv2.imencode(".jpg", fish_photo())[1].tobytes(), "image/jpeg")}
    photo_url = f"/api/fish/{fish.json()['id']}/photos"
    assert client.post(f"{photo_url}/A", files=uploaded).status_code == 200
    backup = client.get("/api/backup")
    assert backup.status_code == 200, backup.text

    assert client.patch(round_url, json={"notes": "Added after backup"}).status_code == 200
    assert client.post(f"{photo_url}/B", files=uploaded).status_code == 200
    db = client.app.state.services.db
    live_records = {table: db.all(f"SELECT * FROM {table} ORDER BY id") for table in ("rounds", "fish", "photos")}
    settings = client.app.state.settings
    live_photos = {path: path.read_bytes() for path in settings.uploads_dir.rglob("*") if path.is_file()}
    assert len(live_photos) == 4
    yield backup.content

    assert client.get(round_url).status_code == 200
    for table, rows in live_records.items():
        assert db.all(f"SELECT * FROM {table} ORDER BY id") == rows
    assert {path: path.read_bytes() for path in settings.uploads_dir.rglob("*") if path.is_file()} == live_photos
    assert not list(settings.data_dir.glob(".restore-*"))
    assert not list(settings.data_dir.glob(".uploads-before-restore-*"))


@pytest.mark.parametrize(("damage", "message"), [
    ("database", "The backup database is damaged."),
    ("photo-crc", "could not be read"),
    ("expanded-size", "The backup is too large to restore."),
])
def test_restore_rejects_damaged_or_oversize_archive(app_client, restore_with_live_photos, monkeypatch, damage, message):
    backup = restore_with_live_photos
    with zipfile.ZipFile(io.BytesIO(backup)) as original:
        if damage == "expanded-size":
            expanded = sum(info.file_size for info in original.infolist())
            monkeypatch.setattr("tilapiers.services.MAX_RESTORE_EXPANDED_BYTES", expanded - 1)
        else:
            rewritten = io.BytesIO()
            with zipfile.ZipFile(rewritten, "w", compression=zipfile.ZIP_STORED) as archive:
                for name in original.namelist():
                    data = b"damaged database" if damage == "database" and name == "tilapiers.db" else original.read(name)
                    archive.writestr(name, data)
            backup = bytearray(rewritten.getvalue())
            if damage == "photo-crc":
                with zipfile.ZipFile(rewritten) as archive:
                    photo = next(info for info in archive.infolist() if info.filename.startswith("uploads/"))
                name_size, extra_size = struct.unpack_from("<HH", backup, photo.header_offset + 26)
                backup[photo.header_offset + 30 + name_size + extra_size] ^= 1

    response = app_client.post("/api/restore", files={"file": ("backup.zip", bytes(backup), "application/zip")})
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]


def test_restore_rejects_schema_missing_users_id(app_client, restore_with_live_photos, tmp_path):
    database = tmp_path / "incompatible.db"
    with zipfile.ZipFile(io.BytesIO(restore_with_live_photos)) as original:
        database.write_bytes(original.read("tilapiers.db"))
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("ALTER TABLE users RENAME TO users_original")
            conn.execute("CREATE TABLE users AS SELECT username, full_name, role, pw_hash, active, created_at "
                         "FROM users_original")
            conn.execute("DROP TABLE users_original")
        corrupted = io.BytesIO()
        with zipfile.ZipFile(corrupted, "w") as archive:
            archive.write(database, "tilapiers.db")
            for name in original.namelist():
                if name.startswith("uploads/"):
                    archive.writestr(name, original.read(name))

    service = app_client.app.state.services
    users = service.db.all("SELECT * FROM users")
    response = app_client.post("/api/restore", files={"file": ("backup.zip", corrupted.getvalue(), "application/zip")})
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "The backup database does not match this version of Tilapiers."
    assert service.db.all("SELECT * FROM users") == users


@pytest.mark.parametrize("path_in_uploads", [True, False], ids=["absent-uploads", "outside-uploads"])
def test_restore_rejects_missing_referenced_media(app_client, restore_with_live_photos, tmp_path, path_in_uploads):
    with zipfile.ZipFile(io.BytesIO(restore_with_live_photos)) as original:
        database = tmp_path / "missing-media.db"
        database.write_bytes(original.read("tilapiers.db"))
        rewritten = io.BytesIO()
        with zipfile.ZipFile(rewritten, "w") as archive:
            if not path_in_uploads:
                with closing(sqlite3.connect(database)) as conn, conn:
                    conn.execute("UPDATE photos SET path = 'some-other-folder/fish.jpg'")
                for name in original.namelist():
                    if name.startswith("uploads/"):
                        archive.writestr(name, original.read(name))
            archive.write(database, "tilapiers.db")

    response = app_client.post("/api/restore", files={"file": ("backup.zip", rewritten.getvalue(), "application/zip")})
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "The backup is missing some of its photos."


@pytest.mark.parametrize("entry", ["database", "photo"])
def test_restore_rejects_invalid_deflate(app_client, restore_with_live_photos, entry):
    backup = bytearray(restore_with_live_photos)
    with zipfile.ZipFile(io.BytesIO(backup)) as original:
        target = original.getinfo("tilapiers.db") if entry == "database" else next(
            info for info in original.infolist() if info.filename.startswith("uploads/")
        )
        assert target.compress_type == zipfile.ZIP_DEFLATED
    name_size, extra_size = struct.unpack_from("<HH", backup, target.header_offset + 26)
    start = target.header_offset + 30 + name_size + extra_size
    # BTYPE=3 is reserved in DEFLATE. Verify that the decompressor raises before the CRC check.
    backup[start] = 0x07
    with zipfile.ZipFile(io.BytesIO(backup)) as malformed, pytest.raises(zlib.error):
        malformed.read(target.filename)

    response = app_client.post("/api/restore", files={"file": ("backup.zip", bytes(backup), "application/zip")})
    assert response.status_code == 400, response.text
    expected = ("The backup database could not be read." if entry == "database"
                else f"The backup photo {target.filename} could not be read.")
    assert response.json()["detail"] == expected


@pytest.mark.parametrize("blocked_rename", [None, "move-new-aside", "move-old-back"],
                         ids=["clean-rollback", "new-folder-locked", "old-folder-locked"])
def test_restore_final_database_copy_failure_preserves_live_uploads(
    app_client, restore_with_live_photos, monkeypatch, blocked_rename,
):
    service = app_client.app.state.services
    settings = service.settings
    uploads = settings.uploads_dir
    live_media = {p.relative_to(uploads): p.read_bytes() for p in uploads.rglob("*.jpg")}
    blocked = []
    rename = Path.rename

    def deny_swap_back(source, target):
        if ((blocked_rename == "move-new-aside" and Path(target).name == "uploads-discarded")
                or (blocked_rename == "move-old-back" and source.name.startswith(".uploads-before-restore-"))):
            blocked.append((source, target))
            raise PermissionError("simulated Windows file lock")
        return rename(source, target)

    def fail_backup(destination):
        assert destination is service.db.conn
        assert len(list(service.settings.uploads_dir.rglob("*.jpg"))) == 2
        assert len(list(service.settings.data_dir.glob(".uploads-before-restore-*"))) == 1
        raise sqlite3.OperationalError("simulated final backup failure")

    class FailingBackupDatabase(Database):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.conn = SimpleNamespace(close=self.conn.close, backup=fail_backup)

    with monkeypatch.context() as patch:
        patch.setattr("tilapiers.services.Database", FailingBackupDatabase)
        patch.setattr(Path, "rename", deny_swap_back)
        with pytest.raises(sqlite3.OperationalError, match="simulated final backup failure"):
            app_client.post("/api/restore", files={"file": ("backup.zip", restore_with_live_photos, "application/zip")})

    held_folders = list(settings.data_dir.glob(".uploads-before-restore-*"))
    if blocked_rename is None:
        assert blocked == held_folders == []
    else:
        assert len(blocked) == len(held_folders) == 1
        held, = held_folders
        assert {p.relative_to(held): p.read_bytes() for p in held.rglob("*.jpg")} == live_media
        # Recover the fixture's live paths after verifying that the preserved folder survived.
        if uploads.exists():
            uploads.rename(settings.data_dir / "failed-restore-uploads")
        held.rename(uploads)


@pytest.mark.parametrize(("path", "content_type", "limit_mib"), [
    ("/api/fish/1/photos/A", "multipart/form-data", 21),
    ("/api/rounds/1/batch-photo", "multipart/form-data", 21),
    ("/api/rounds/1/capture", "multipart/form-data", 21),
    ("/api/restore", "multipart/form-data", 2049),
    ("/api/ponds", "application/json", 5),
])
def test_declared_oversize_rejected_before_body_parsing(app_client, path, content_type, limit_mib):
    def unread_body():
        pytest.fail("Oversized declared body was read")
        yield b""

    response = app_client.post(path, content=unread_body(), headers={
        "Content-Type": content_type,
        "Content-Length": str(limit_mib * 1024 * 1024 + 1),
    })
    assert response.status_code == 413, response.text
    assert response.json() == {"detail": "Upload is too large."}


@pytest.mark.parametrize("path", ["/api/fish/1/photos/A", "/api/rounds/1/capture"])
def test_chunked_oversize_multipart_stops_reading_and_returns_413(app_client, path):
    async def body():
        yield (b'--chunk-boundary\r\nContent-Disposition: form-data; name="file"; filename="large.jpg"\r\n'
               b'Content-Type: image/jpeg\r\n\r\n')
        chunk = b"x" * (1024 * 1024)
        for _ in range(21):
            yield chunk
        pytest.fail("The middleware read past its 21 MiB body limit")

    async def upload():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_client.app),
                                     base_url="http://testserver") as client:
            return await client.post(path, content=body(), headers={
                "Content-Type": "multipart/form-data; boundary=chunk-boundary",
            })

    response = asyncio.run(upload())
    assert "content-length" not in response.request.headers
    assert response.request.headers["transfer-encoding"] == "chunked"
    assert response.status_code == 413, response.text
    assert response.json() == {"detail": "Upload is too large."}
