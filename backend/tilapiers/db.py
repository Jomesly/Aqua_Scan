"""SQLite storage. One connection shared across threads behind a lock (WAL mode)."""

from contextlib import contextmanager
import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

USERS_ROLE_CHECK_RE = re.compile(r"CHECK\s*\(\s*role\s+IN", re.IGNORECASE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    full_name TEXT,
    role TEXT NOT NULL DEFAULT 'operator',
    pw_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ponds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    location TEXT,
    setup TEXT,
    stocked_at TEXT,
    stocked_count INTEGER,
    archived INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'real',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS threshold_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user TEXT,
    changes_json TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS weight_models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    created_by TEXT,
    kind TEXT NOT NULL,
    model_json TEXT NOT NULL,
    fit_json TEXT,
    includes_demo INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pond_id INTEGER NOT NULL REFERENCES ponds(id),
    sampled_at TEXT NOT NULL,
    days_of_culture REAL,
    fish_count_n INTEGER,
    board_mode INTEGER NOT NULL DEFAULT 0,
    capture_condition TEXT,
    capture_mode TEXT NOT NULL DEFAULT 'single',
    notes TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    snapshot_json TEXT,
    completed_at REAL,
    tech_health TEXT,
    tech_readiness TEXT,
    tech_by TEXT,
    created_by TEXT,
    source TEXT NOT NULL DEFAULT 'real',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS fish (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id INTEGER NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    scale_weight_g REAL,
    ruler_length_cm REAL,
    cls TEXT,
    conf REAL,
    sides INTEGER NOT NULL DEFAULT 0,
    length_cm REAL,
    area_cm2 REAL,
    est_weight_g REAL,
    k REAL,
    status TEXT,
    reasons_json TEXT,
    tech_signs TEXT,
    tech_note TEXT,
    reviewed_by TEXT,
    reviewed_at REAL,
    source TEXT NOT NULL DEFAULT 'real',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fish_id INTEGER NOT NULL REFERENCES fish(id) ON DELETE CASCADE,
    side TEXT NOT NULL,
    path TEXT NOT NULL,
    annotated_path TEXT,
    ok INTEGER NOT NULL,
    current INTEGER NOT NULL DEFAULT 1,
    result_json TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fish_round ON fish(round_id);
CREATE INDEX IF NOT EXISTS idx_photos_fish ON photos(fish_id);
CREATE TABLE IF NOT EXISTS batch_checks (
    round_id INTEGER NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    system_count INTEGER NOT NULL,
    hand_count INTEGER,
    note TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (round_id, batch_id)
);
CREATE TABLE IF NOT EXISTS content (key TEXT PRIMARY KEY, title TEXT, body_md TEXT, updated_at REAL);
"""


class Database:
    def __init__(self, path, snapshot_before_migrate=True):
        self.path = str(path)
        self._lock = threading.RLock()
        self._in_tx = False
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.pre_migrate_snapshot = None
        if snapshot_before_migrate and self._needs_upgrade():
            self.pre_migrate_snapshot = self._snapshot()
        self.conn.executescript(SCHEMA)
        self._drop_role_check()
        self.migrate_legacy()

    def _needs_upgrade(self):
        """True when an existing database was written by an older version (role CHECK, no capture_mode, old labels)."""
        from .rules.health import LEGACY_REFER

        tables = {r["name"]: r["sql"] or "" for r in
                  self.conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")}
        if "users" not in tables:
            return False  # a new, empty database: nothing to protect
        if USERS_ROLE_CHECK_RE.search(tables["users"]):
            return True
        if "rounds" in tables:
            cols = {row["name"] for row in self.conn.execute("PRAGMA table_info(rounds)")}
            if "capture_mode" not in cols:
                return True
        if "batch_checks" not in tables:
            return True
        if "fish" in tables and self.conn.execute(
                "SELECT 1 FROM fish WHERE status = ? OR cls IN ('TiLV', 'Aeromonas', 'No visible defect') LIMIT 1",
                (LEGACY_REFER,)).fetchone():
            return True
        return False

    def _snapshot(self):
        """Copy the database, as it is before any upgrade, next to itself: <db>.pre-migrate-<timestamp>.

        Lives in the same (gitignored) data directory as the database, never in the repository.
        """
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = Path(self.path).with_name(f"{Path(self.path).name}.pre-migrate-{stamp}")
        n = 1
        while target.exists():
            target = Path(self.path).with_name(f"{Path(self.path).name}.pre-migrate-{stamp}-{n}")
            n += 1
        dst = sqlite3.connect(str(target))
        try:
            self.conn.backup(dst)
        finally:
            dst.close()
        log.info("Database upgrade: saved the pre-upgrade copy to %s", target)
        return target

    def migrate_legacy(self):
        """Bring records written by older versions up to the current labels. Idempotent; also run after a restore."""
        with self._lock:
            self._add_capture_mode()
            self._rename_disease_labels()
            self._rename_refer_label()
            self.conn.commit()

    def _add_capture_mode(self):
        """Rounds from before batch photo mode get capture_mode = 'single'. Additive and idempotent."""
        cols = {row["name"] for row in self.conn.execute("PRAGMA table_info(rounds)")}
        if "capture_mode" not in cols:
            self.conn.execute("ALTER TABLE rounds ADD COLUMN capture_mode TEXT NOT NULL DEFAULT 'single'")

    def _rename_refer_label(self):
        """The severe status was "Refer to technician"; it is now "Needs action". Idempotent."""
        from .rules.health import LEGACY_REFER, REFER

        self.conn.execute("UPDATE fish SET status = ? WHERE status = ?", (REFER, LEGACY_REFER))
        self.conn.execute("UPDATE rounds SET tech_health = ? WHERE tech_health = ?", (REFER, LEGACY_REFER))
        for table, col in (("fish", "reasons_json"), ("rounds", "snapshot_json"), ("content", "body_md")):
            self.conn.execute(f"UPDATE {table} SET {col} = REPLACE({col}, ?, ?) WHERE {col} LIKE ?",
                              (LEGACY_REFER, REFER, f"%{LEGACY_REFER}%"))
        old_reasons = (("Set the fish apart until the technician checks it.", "Set the fish apart and check it closely."),
                       ("K not measured (no scale or no weight).",
                        "K not measured (enter the scale weight and ruler length)."))
        for table, col in (("fish", "reasons_json"), ("rounds", "snapshot_json")):
            for old, new in old_reasons:
                self.conn.execute(f"UPDATE {table} SET {col} = REPLACE({col}, ?, ?) WHERE {col} LIKE ?",
                                  (old, new, f"%{old}%"))

    def _drop_role_check(self):
        """Rebuild legacy users table to drop the CHECK (role IN ...) constraint. Idempotent."""
        with self._lock:
            row = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'"
            ).fetchone()
            if not row or not USERS_ROLE_CHECK_RE.search(row["sql"] or ""):
                return
            self.conn.commit()
            old_level = self.conn.isolation_level
            self.conn.isolation_level = None
            try:
                self.conn.execute("BEGIN")
                self.conn.execute(
                    """
                    CREATE TABLE users_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL UNIQUE,
                        full_name TEXT,
                        role TEXT NOT NULL DEFAULT 'operator',
                        pw_hash TEXT NOT NULL,
                        active INTEGER NOT NULL DEFAULT 1,
                        created_at REAL NOT NULL
                    )
                    """
                )
                self.conn.execute(
                    "INSERT INTO users_new (id, username, full_name, role, pw_hash, active, created_at) "
                    "SELECT id, username, full_name, 'operator', pw_hash, active, created_at FROM users"
                )
                self.conn.execute("DROP TABLE users")
                self.conn.execute("ALTER TABLE users_new RENAME TO users")
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
            finally:
                self.conn.isolation_level = old_level

    def _rename_disease_labels(self):
        """Older records named diseases (TiLV, Aeromonas); the app now flags visible defects. Idempotent."""
        from .rules.health import DEFECT_DESCRIPTIONS, EROSION, HEALTHY, RED_SORES

        for old, new in (("TiLV", EROSION), ("Aeromonas", RED_SORES), ("No visible defect", HEALTHY)):
            self.conn.execute("UPDATE fish SET cls = ? WHERE cls = ?", (new, old))
        for old, new in (("tilv", "erosion"), ("aeromonas", "red_sores")):
            self.conn.execute("UPDATE fish SET tech_signs = ? WHERE tech_signs = ?", (new, old))
        texts = [("No visible signs screened.", "No visible defect flagged.")]
        for old, new in (("TiLV", EROSION), ("Aeromonas", RED_SORES)):
            seen = f"{new} ({DEFECT_DESCRIPTIONS[new]})"
            texts += [(f"Possible signs consistent with {old},", f"Possible {seen},"),
                      (f"Signs consistent with {old} at", f"{seen} flagged at"), (f'"{old}"', f'"{new}"')]
        texts.append(('"No visible defect"', f'"{HEALTHY}"'))
        for table, col in (("fish", "reasons_json"), ("rounds", "snapshot_json"), ("photos", "result_json")):
            for old, new in texts:
                self.conn.execute(f"UPDATE {table} SET {col} = REPLACE({col}, ?, ?) WHERE {col} LIKE ?",
                                  (old, new, f"%{old}%"))

    def all(self, sql, params=()):
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        with self._lock:
            row = self.conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    @contextmanager
    def transaction(self):
        """Atomic multi-statement transaction; suppresses intermediate commits in run()/insert()/update()."""
        with self._lock:
            if self._in_tx:
                yield
                return
            self.conn.commit()
            old_level = self.conn.isolation_level
            self.conn.isolation_level = None
            self._in_tx = True
            try:
                self.conn.execute("BEGIN")
                yield
                self.conn.execute("COMMIT")
            except Exception:
                try:
                    self.conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                self._in_tx = False
                self.conn.isolation_level = old_level

    def run(self, sql, params=()):
        with self._lock:
            cur = self.conn.execute(sql, params)
            if not self._in_tx:
                self.conn.commit()
            return cur.lastrowid

    def insert(self, table, values):
        values = {"created_at": time.time(), **values} if table not in ("settings", "content", "threshold_history") \
            else values
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        return self.run(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))

    def update(self, table, row_id, values):
        if not values:
            return
        sets = ", ".join(f"{k} = ?" for k in values)
        self.run(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), row_id))

    def get_setting(self, key, default=None):
        row = self.one("SELECT value_json FROM settings WHERE key = ?", (key,))
        return json.loads(row["value_json"]) if row else default

    def set_setting(self, key, value):
        self.run("INSERT INTO settings (key, value_json) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json", (key, json.dumps(value)))

    def close(self):
        with self._lock:
            self.conn.close()
