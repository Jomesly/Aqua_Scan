import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import zipfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import FakeScreener

from tilapiers.db import Database
from tilapiers.seed import FAQS, seed_base
from tilapiers.services import Services


REPO = Path(__file__).resolve().parents[2]
LEGACY = "Refer to technician"
LABEL = "Needs action"
TABLES = ("users", "ponds", "rounds", "fish", "photos", "content", "weight_models")

# Run in the archived backend so Database and seed_base are the actual old code.
BUILD_LEGACY = """
import json
import sys
from pathlib import Path

from tilapiers.config import Settings
from tilapiers.db import Database
from tilapiers.seed import seed_base
from tilapiers.services import Services

sys.path.append(sys.argv[3])
from fakes import FakeScreener

data = Path(sys.argv[1])
settings = Settings.from_env(data_dir=data)
db = Database(settings.db_path)
svc = Services(db, settings, FakeScreener())
seed_base(svc, demo=sys.argv[2] == "demo")
if sys.argv[2] == "demo":
    label = "Refer to technician"
    db.update("fish", 1, {"status": label, "reasons_json": json.dumps([label])})
    db.update("rounds", 1, {"tech_health": label, "snapshot_json": json.dumps({"health": {"status": label}})})
    raw = settings.uploads_dir / "round_1" / "original.jpg"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"legacy photo")
    db.insert("photos", {"fish_id": 1, "side": "A", "path": str(raw), "ok": 1})
else:
    svc.set_content("about", "Local About", "Notes edited by the pond operator.")
if len(sys.argv) > 4:
    (data / "backup.zip").write_bytes(svc.backup_zip())
db.close()
"""


@pytest.fixture(scope="module")
def archived_backend(tmp_path_factory):
    checkout = tmp_path_factory.mktemp("web-e0ed8d8")
    archive = subprocess.check_output(
        ["git", "archive", "--format=zip", "e0ed8d8", "backend/tilapiers"], cwd=REPO, timeout=30,
    )
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        source.extractall(checkout)
    return checkout / "backend"


@pytest.fixture
def old_db(tmp_path, archived_backend):
    def build(demo, backup=False):
        directory = tmp_path / "old-installation"
        directory.mkdir()
        command = [sys.executable, "-c", BUILD_LEGACY, str(directory), "demo" if demo else "non-demo",
                   str(Path(__file__).resolve().parent)]
        if backup:
            command.append("backup")
        subprocess.run(
            command,
            check=True, cwd=archived_backend, timeout=60,
            env={**os.environ, "TILAPIERS_ADMIN_PASSWORD": "existing-admin-password"},
        )
        return directory / "tilapiers.db"

    return build


def row_counts(conn):
    return {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in TABLES}


def test_base_upgrade_preserves_demo_records_and_makes_one_local_snapshot(old_db, tmp_path, monkeypatch):
    path = old_db(demo=True)
    with closing(sqlite3.connect(path)) as before:
        counts = row_counts(before)
        assert counts["ponds"] == 2 and counts["rounds"] == 9 and counts["fish"] == 180
        users = before.execute("SELECT id, username, pw_hash, active FROM users ORDER BY id").fetchall()
        assert before.execute("SELECT status FROM fish WHERE id = 1").fetchone() == (LEGACY,)
        assert "capture_mode" not in {r[1] for r in before.execute("PRAGMA table_info(rounds)")}
    working_dir = tmp_path / "unrelated-working-directory"
    working_dir.mkdir()
    monkeypatch.chdir(working_dir)

    with closing(Database(path)) as db:
        snapshot = db.pre_migrate_snapshot
        assert snapshot is not None and snapshot.parent == path.parent
        assert snapshot.is_file()
        assert row_counts(db.conn) == counts
        assert [tuple(row) for row in db.conn.execute(
            "SELECT id, username, pw_hash, active FROM users ORDER BY id"
        )] == users
        assert db.all("SELECT DISTINCT capture_mode FROM rounds") == [{"capture_mode": "single"}]
        assert {r["name"] for r in db.all("PRAGMA table_info(batch_checks)")} == {
            "round_id", "batch_id", "system_count", "hand_count", "note", "updated_at",
        }
        assert db.all("SELECT * FROM batch_checks") == []
        assert db.one("SELECT status, reasons_json FROM fish WHERE id = 1") == {
            "status": LABEL, "reasons_json": json.dumps([LABEL]),
        }
        assert db.one("SELECT tech_health, snapshot_json FROM rounds WHERE id = 1") == {
            "tech_health": LABEL, "snapshot_json": json.dumps({"health": {"status": LABEL}}),
        }
        assert LABEL in db.one("SELECT body_md FROM content WHERE key = 'faqs'")["body_md"]
        db.run("UPDATE users SET role = 'field operator' WHERE id = 1")
        assert db.one("SELECT role FROM users WHERE id = 1")["role"] == "field operator"
        assert db.all("PRAGMA foreign_key_check") == []

    with closing(sqlite3.connect(snapshot)) as copy:
        assert row_counts(copy) == counts
        assert "CHECK" in copy.execute("SELECT sql FROM sqlite_master WHERE name = 'users'").fetchone()[0]
        assert "capture_mode" not in {r[1] for r in copy.execute("PRAGMA table_info(rounds)")}
        assert copy.execute("SELECT tech_health FROM rounds WHERE id = 1").fetchone() == (LEGACY,)
    with closing(Database(path)) as reopened:
        assert reopened.pre_migrate_snapshot is None
        assert row_counts(reopened.conn) == counts
    assert list(tmp_path.rglob("*.pre-migrate-*")) == [snapshot]


def test_fresh_database_makes_no_snapshot(tmp_path):
    with closing(Database(tmp_path / "fresh.db")) as db:
        assert db.pre_migrate_snapshot is None
    assert list(tmp_path.rglob("*.pre-migrate-*")) == []


def test_legacy_fish_label_alone_triggers_a_snapshot(tmp_path):
    path = tmp_path / "current-schema.db"
    with closing(Database(path)) as db:
        pond_id = db.insert("ponds", {"name": "Pond"})
        round_id = db.insert("rounds", {"pond_id": pond_id, "sampled_at": "2026-01-01"})
        fish_id = db.insert("fish", {"round_id": round_id, "code": "F01", "status": LEGACY})

    with closing(Database(path)) as db:
        assert db.pre_migrate_snapshot is not None
        assert db.one("SELECT status FROM fish WHERE id = ?", (fish_id,))["status"] == LABEL
        with closing(sqlite3.connect(db.pre_migrate_snapshot)) as old:
            assert old.execute("SELECT status FROM fish WHERE id = ?", (fish_id,)).fetchone() == (LEGACY,)


def test_snapshot_chooses_next_suffix_without_overwriting_old_copies(old_db, monkeypatch):
    path = old_db(demo=False)
    stamp = "20261215-123456"
    monkeypatch.setattr("tilapiers.db.time", SimpleNamespace(strftime=lambda _: stamp))
    first = path.with_name(f"{path.name}.pre-migrate-{stamp}")
    second = first.with_name(f"{first.name}-1")
    first.write_bytes(b"first backup")
    second.write_bytes(b"second backup")
    with closing(Database(path)) as db:
        assert db.pre_migrate_snapshot == first.with_name(f"{first.name}-2")
        assert db.pre_migrate_snapshot.is_file()
    assert first.read_bytes() == b"first backup"
    assert second.read_bytes() == b"second backup"


def test_role_rebuild_rolls_back_after_the_old_table_is_dropped(old_db, monkeypatch):
    path = old_db(demo=False)
    connect = sqlite3.connect

    def block_rename(*args):
        conn = connect(*args, check_same_thread=False)

        def authorize(action, _schema, name, _database, _source):
            if action == sqlite3.SQLITE_ALTER_TABLE and name == "users_new":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn.set_authorizer(authorize)
        return conn

    with closing(connect(path)) as original:
        users = original.execute("SELECT * FROM users").fetchall()
        schema = original.execute("SELECT sql FROM sqlite_master WHERE name = 'users'").fetchone()
    connection = block_rename(path)
    with closing(connection), monkeypatch.context() as patch:
        patch.setattr("tilapiers.db.sqlite3.connect", lambda *_args, **_kwargs: connection)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            Database(path, snapshot_before_migrate=False)
        assert not connection.in_transaction
    with closing(connect(path)) as after:
        assert after.execute("SELECT * FROM users").fetchall() == users
        assert after.execute("SELECT sql FROM sqlite_master WHERE name = 'users'").fetchone() == schema
        assert after.execute("SELECT name FROM sqlite_master WHERE name = 'users_new'").fetchone() is None


@pytest.mark.parametrize("demo", [True, False], ids=["demo-with-photo", "operator-without-photos"])
def test_restore_base_backup_upgrades_schema_and_rebases_media(old_db, settings, demo):
    path = old_db(demo=demo, backup=True)
    with closing(sqlite3.connect(path)) as original:
        counts = row_counts(original)
    backup = path.with_name("backup.zip").read_bytes()

    settings.data_dir.mkdir()
    with closing(Database(settings.db_path)) as db:
        svc = Services(db, settings, FakeScreener())
        svc.create_pond({"name": "Replaced by restore"})
        svc.restore_zip(backup)
        assert row_counts(db.conn) == counts
        assert db.all("SELECT * FROM batch_checks") == []
        assert "CHECK" not in db.one("SELECT sql FROM sqlite_master WHERE name = 'users'")["sql"]
        if demo:
            assert db.one("SELECT name FROM ponds WHERE id = 1")["name"] == "Pond 1 - Earthen (demo)"
            assert db.one("SELECT capture_mode, tech_health FROM rounds WHERE id = 1") == {
                "capture_mode": "single", "tech_health": LABEL,
            }
            assert db.one("SELECT status FROM fish WHERE id = 1") == {"status": LABEL}
            photo = Path(svc.photo_file(1, "raw"))
            assert photo == settings.uploads_dir / "round_1" / "original.jpg"
            assert photo.read_bytes() == b"legacy photo"
        else:
            assert svc.authenticate("admin", "existing-admin-password")["username"] == "admin"
            assert svc.get_content("about")["body_md"] == "Notes edited by the pond operator."
            assert list(settings.uploads_dir.iterdir()) == []
    assert list(settings.data_dir.glob("*.pre-migrate-*")) == []


def test_auto_round_and_live_batch_check_round_trip(capture_client, capture_url, photo_upload):
    client = capture_client
    capture = client.post(f"{capture_url}/capture", files=photo_upload)
    assert capture.status_code == 200
    batch = capture.json()["batch"]
    path = f"{capture_url}/batches/{batch['id']}"
    assert client.post(f"{capture_url}/complete").status_code == 200
    assert client.patch(path, json={"hand_count": 3, "note": "After completion"}).status_code == 200
    original = client.get(batch["annotated_url"]).content
    backup = client.get("/api/backup")
    assert backup.status_code == 200
    assert client.patch(path, json={"hand_count": 8}).status_code == 200
    svc = client.app.state.services
    svc.restore_zip(backup.content)
    restored = svc.get_round(capture.json()["round"]["id"])
    assert (restored["capture_mode"], restored["status"]) == ("auto", "completed")
    [check] = restored["batches"]
    assert (check["id"], check["system_count"], check["hand_count"], check["note"]) == (
        batch["id"], 2, 3, "After completion",
    )
    photo = restored["fish"][0]["photos"][0]
    assert Path(svc.photo_file(photo["id"], "annotated")).read_bytes() == original


def test_non_demo_upgrade_keeps_admin_refreshes_base_faq_and_keeps_edited_about(old_db, settings):
    path = old_db(demo=False)
    with closing(sqlite3.connect(path)) as old:
        faq, = old.execute("SELECT body_md FROM content WHERE key = 'faqs'").fetchone()
        assert hashlib.sha256(faq.encode("utf8")).hexdigest() == (
            "457d13d65e415b5036c15a88b27d9dcff403a00108888c3021db1be389ce9ce5"
        )
    with closing(Database(path)) as db:
        svc = Services(db, settings, FakeScreener())
        seed_base(svc, demo=False)
        assert db.all("SELECT username, active FROM users") == [{"username": "admin", "active": 1}]
        assert svc.authenticate("admin", "existing-admin-password")["username"] == "admin"
        assert svc.authenticate("operator", "operator123") is None
        assert svc.get_content("faqs")["body_md"] == FAQS
        assert svc.get_content("about")["body_md"] == "Notes edited by the pond operator."


def _rewrite_backup_db(backup, tmp_path, mutate):
    """Return a backup zip whose tilapiers.db was changed by `mutate(connection)`."""
    source = tmp_path / "source-backup"
    with zipfile.ZipFile(io.BytesIO(backup)) as z:
        z.extractall(source)
    with closing(sqlite3.connect(source / "tilapiers.db")) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        mutate(conn)
        conn.commit()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(source).as_posix())
    return out.getvalue()


def test_restoring_a_backup_without_batch_checks_creates_the_table(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "operator-test-password")
    settings.data_dir.mkdir()
    with closing(Database(settings.db_path)) as db:
        svc = Services(db, settings, FakeScreener())
        seed_base(svc, demo=False)
        pond_id = svc.create_pond({"name": "Before restore"})["id"]
        old = _rewrite_backup_db(svc.backup_zip(), tmp_path, lambda conn: conn.execute("DROP TABLE batch_checks"))
        with zipfile.ZipFile(io.BytesIO(old)) as z:
            (tmp_path / "probe.db").write_bytes(z.read("tilapiers.db"))
        with closing(sqlite3.connect(tmp_path / "probe.db")) as probe:
            names = {r[0] for r in probe.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "batch_checks" not in names  # the fixture really is a pre-batch_checks backup
        svc.restore_zip(old)
        assert db.all("SELECT * FROM batch_checks") == []
        round_id = svc.create_round(pond_id, {"capture_mode": "auto"}, "operator")["id"]
        db.run("INSERT INTO batch_checks (round_id, batch_id, system_count, hand_count, updated_at) "
               "VALUES (?, ?, ?, ?, ?)", (round_id, "1", 2, 3, 0))
        assert db.one("SELECT hand_count FROM batch_checks")["hand_count"] == 3


def test_restore_rejects_a_backup_with_broken_foreign_keys_and_keeps_live_data(settings, tmp_path, monkeypatch):
    from tilapiers.services import Invalid

    monkeypatch.setenv("TILAPIERS_OPERATOR_PASSWORD", "operator-test-password")
    settings.data_dir.mkdir()
    with closing(Database(settings.db_path)) as db:
        svc = Services(db, settings, FakeScreener())
        seed_base(svc, demo=False)
        svc.create_pond({"name": "Live pond"})

        def orphan(conn):
            conn.execute("INSERT INTO fish (round_id, code, source, status, created_at) "
                         "VALUES (9999, 'F01', 'real', 'Unscreened', '2026-01-01')")

        broken = _rewrite_backup_db(svc.backup_zip(), tmp_path, orphan)
        with pytest.raises(Invalid, match="broken references"):
            svc.restore_zip(broken)
        assert [p["name"] for p in svc.list_ponds()] == ["Live pond"]
        assert db.all("SELECT * FROM fish") == []
