"""Domain services: sampling rounds, per-fish processing, statuses, maintenance,
evaluation and backups, on top of the pure rules and the database."""

import csv
import io
import json
import logging
import math
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import cv2

from . import auth
from .db import Database
from .rules import evaluation as ev
from .rules import harvest, health, weight
from .rules.thresholds import BOUNDS, FRACTIONS, GROUPS, LABELS, MIN_INT, POSITIVE, Thresholds
from .vision import pipeline, quality

log = logging.getLogger(__name__)

SIDES = ("A", "B")
CAPTURE_MODES = ("single", "batch", "auto")
BATCH_ID_RE = re.compile(r"^\d{1,20}$")
FISH_CODE_RE = re.compile(r"^F(\d+)$")
# Uncompressed size cap for a backup being restored (the upload itself is capped at 2 GB in api.py).
MAX_RESTORE_EXPANDED_BYTES = 8 * 1024 * 1024 * 1024
TECH_SIGNS = ("none", "erosion", "red_sores", "other")
HEALTH_LABELS = [health.NORMAL, health.WATCH, health.REFER]
READY_LABELS = [harvest.NOT_READY, harvest.APPROACHING, harvest.READY]


class NotFound(Exception):
    pass


class Invalid(Exception):
    pass


class Conflict(Exception):
    pass


_UNSET = object()


def _csv_safe(value):
    """Guard against spreadsheet formula injection on string cells."""
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _today():
    return date.today().isoformat()


def _days_between(start_iso, end_iso):
    try:
        return (datetime.fromisoformat(end_iso[:10]) - datetime.fromisoformat(start_iso[:10])).days
    except (TypeError, ValueError):
        return None


def _first(*values):
    """The first value that is not None: a manual measurement wins over a photo estimate."""
    return next((v for v in values if v is not None), None)


@dataclass
class _Pending:
    """One photo between upload and save; see Services._pending_photo."""

    stamp: int
    raw: Path
    ann: Path
    ann_tmp: Path
    gen: int
    t: Thresholds
    placed: bool = False
    keep: bool = False

    def place_annotation(self, wanted):
        """Move the finished drawing next to the photo (call under the round lock); its stored path or None."""
        if not wanted or not self.ann_tmp.exists():
            return None
        self.ann_tmp.replace(self.ann)
        self.placed = True
        return str(self.ann)


class Services:
    def __init__(self, db, settings, screener, segmenter=None):
        self.db = db
        self.settings = settings
        self.screener = screener
        self._segmenter = segmenter
        # Serialises writes that must see a consistent round (batch photos vs complete/delete, restore).
        self._round_lock = threading.RLock()
        self._last_stamp = 0  # newest photo/batch id handed out, under _round_lock
        self._restore_gen = 0  # bumped by every restore; uploads screened across a restore are dropped
        # Password check + session epoch read are atomic with password changes.
        self._auth_lock = threading.Lock()
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ cutoffs
    def thresholds(self):
        return Thresholds.from_dict(self.db.get_setting("thresholds", {}))

    def thresholds_meta(self):
        hist = self.db.all("SELECT * FROM threshold_history ORDER BY id DESC LIMIT 100")
        for h in hist:
            h["changes"] = json.loads(h.pop("changes_json"))
            h["confirmed"] = bool(h["confirmed"])
        return {"values": self.thresholds().to_dict(), "defaults": Thresholds().to_dict(), "groups": GROUPS,
                "labels": LABELS, "confirmed": bool(self.db.get_setting("thresholds_confirmed", False)),
                "history": hist}

    def update_thresholds(self, changes, user, confirmed=None):
        old = self.thresholds()
        merged = {**old.to_dict(), **{k: v for k, v in (changes or {}).items() if k in old.to_dict()}}
        try:
            new = Thresholds.from_dict(merged)
        except (TypeError, ValueError) as exc:
            raise Invalid("Every cutoff must be a number (whole numbers for round and fish counts).") from exc
        for k in FRACTIONS:
            if not 0 <= getattr(new, k) <= 1:
                raise Invalid(f"{LABELS[k]} must be between 0 and 1.")
        for k, (low, high) in BOUNDS.items():
            if not low <= getattr(new, k) <= high:
                raise Invalid(f"{LABELS[k]} must be between {low:.2f} and {high:.2f}.")
        for k in POSITIVE:
            if getattr(new, k) <= 0:
                raise Invalid(f"{LABELS[k]} must be above 0.")
        for k, low in MIN_INT.items():
            if getattr(new, k) < low:
                raise Invalid(f"{LABELS[k]} must be at least {low}.")
        if new.culture_days_min > new.culture_days_max:
            raise Invalid("The usual culture period must start before it ends.")
        if new.k_min >= new.k_max:
            raise Invalid("K lower limit must be below the upper limit.")
        if new.approaching_share > new.ready_share:
            raise Invalid("The Approaching share cannot be above the Ready share.")
        if new.pond_watch_share > new.pond_refer_share:
            raise Invalid("The pond Watch share cannot be above the pond Refer share.")
        diff = {k: [getattr(old, k), getattr(new, k)] for k in merged if getattr(old, k) != getattr(new, k)}
        self.db.set_setting("thresholds", new.to_dict())
        if confirmed is not None:
            self.db.set_setting("thresholds_confirmed", bool(confirmed))
        if diff or confirmed is not None:
            self.db.insert("threshold_history", {"ts": time.time(), "user": user, "changes_json": json.dumps(diff),
                                                 "confirmed": int(bool(confirmed))})
        self.refresh_drafts()
        return self.thresholds_meta()

    # ------------------------------------------------------------------ users
    def create_user(self, data):
        username = (data.get("username") or "").strip().lower()
        if not username or len(data.get("password") or "") < 6:
            raise Invalid("Username is required and the password needs at least 6 characters.")
        if self.db.one("SELECT id FROM users WHERE username = ?", (username,)):
            raise Invalid("That username is taken.")
        uid = self.db.insert("users", {"username": username, "full_name": data.get("full_name") or username,
                                       "role": "operator", "pw_hash": auth.hash_password(data["password"])})
        return self.get_user(uid)

    def get_user(self, uid):
        u = self.db.one("SELECT id, username, full_name, active, created_at FROM users WHERE id = ?", (uid,))
        if not u:
            raise NotFound("User not found")
        u["active"] = bool(u["active"])
        return u

    def authenticate(self, username, password):
        found = self.login(username, password)
        return found[0] if found else None

    def login(self, username, password):
        """(user, session epoch) for valid credentials, else None. Atomic with change_password, so a login that
        checked the old password can never receive the epoch issued with the new one."""
        with self._auth_lock:
            u = self.db.one("SELECT * FROM users WHERE username = ? AND active = 1",
                            ((username or "").strip().lower(),))
            if not u or not auth.verify_password(password or "", u["pw_hash"]):
                return None
            return self.get_user(u["id"]), self.session_epoch(u["id"])

    def session_epoch(self, uid):
        val = self.db.get_setting(f"session_epoch:{uid}", 0)
        return val if isinstance(val, int) and not isinstance(val, bool) else 0

    def bump_session_epoch(self, uid):
        with self.db._lock:
            next_ep = self.session_epoch(uid) + 1
            self.db.set_setting(f"session_epoch:{uid}", next_ep)
            return next_ep

    def update_profile(self, uid, full_name):
        self.get_user(uid)
        name = (full_name or "").strip()
        if not name or len(name) > 80:
            raise Invalid("Full name must be 1 to 80 characters.")
        self.db.update("users", uid, {"full_name": name})
        return self.get_user(uid)

    def change_password(self, uid, old, new):
        with self._auth_lock:
            u = self.db.one("SELECT * FROM users WHERE id = ?", (uid,))
            if not u or not auth.verify_password(old or "", u["pw_hash"]):
                raise Invalid("Current password is incorrect.")
            if len(new or "") < 6:
                raise Invalid("The new password needs at least 6 characters.")
            new_hash = auth.hash_password(new)
            with self.db._lock:  # hash and epoch change together
                self.db.conn.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (new_hash, uid))
                next_ep = self.session_epoch(uid) + 1
                self.db.conn.execute("INSERT INTO settings (key, value_json) VALUES (?, ?) ON CONFLICT(key) "
                                     "DO UPDATE SET value_json = excluded.value_json",
                                     (f"session_epoch:{uid}", json.dumps(next_ep)))
                self.db.conn.commit()

    # ------------------------------------------------------------------ ponds
    POND_FIELDS = ("name", "location", "setup", "stocked_at", "stocked_count", "archived")

    def create_pond(self, data, source="real"):
        if not (data.get("name") or "").strip():
            raise Invalid("Pond name is required.")
        values = {k: data.get(k) for k in self.POND_FIELDS if k in data}
        values["archived"] = int(bool(values.get("archived", 0)))
        return self.get_pond(self.db.insert("ponds", {**values, "source": source}))

    def update_pond(self, pond_id, data):
        self.get_pond(pond_id)
        values = {k: data[k] for k in self.POND_FIELDS if k in data}
        if "archived" in values:
            values["archived"] = int(bool(values["archived"]))
        self.db.update("ponds", pond_id, values)
        return self.get_pond(pond_id)

    def get_pond(self, pond_id):
        p = self.db.one("SELECT * FROM ponds WHERE id = ?", (pond_id,))
        if not p:
            raise NotFound("Pond not found")
        p["archived"] = bool(p["archived"])
        return p

    def list_ponds(self, include_archived=False):
        sql = "SELECT id FROM ponds" + ("" if include_archived else " WHERE archived = 0") + " ORDER BY name"
        return [self.get_pond(r["id"]) for r in self.db.all(sql)]

    # ------------------------------------------------------------------ rounds
    def create_round(self, pond_id, data, user, source="real"):
        pond = self.get_pond(pond_id)
        capture_mode = data.get("capture_mode")
        capture_mode = "single" if capture_mode is None else capture_mode
        if capture_mode not in CAPTURE_MODES:
            raise Invalid("Capture mode must be single, batch, or auto.")
        sampled_at = data.get("sampled_at") or _today()
        doc = data.get("days_of_culture")
        if doc in (None, "") and pond.get("stocked_at"):
            doc = _days_between(pond["stocked_at"], sampled_at)
        rid = self.db.insert("rounds", {
            "pond_id": pond_id, "sampled_at": sampled_at,
            "days_of_culture": float(doc) if doc not in (None, "") else None,
            "fish_count_n": data.get("fish_count_n") or pond.get("stocked_count"),
            "board_mode": 0,  # no sampling board: every photo is screened directly
            "capture_condition": data.get("capture_condition"), "notes": data.get("notes"),
            "capture_mode": capture_mode, "created_by": user, "source": source})
        return self.get_round(rid)

    def _round_row(self, round_id):
        r = self.db.one("SELECT r.*, p.name AS pond_name FROM rounds r JOIN ponds p ON p.id = r.pond_id "
                        "WHERE r.id = ?", (round_id,))
        if not r:
            raise NotFound("Sampling round not found")
        r["board_mode"] = bool(r["board_mode"])
        return r

    def get_round(self, round_id):
        r = self._round_row(round_id)
        snap = r.pop("snapshot_json")
        fish = self.db.all("SELECT * FROM fish WHERE round_id = ? ORDER BY id", (round_id,))
        r["fish"] = [self._fish_view(f) for f in fish]
        r["batches"] = self._batches(round_id)
        r["assessment"] = self._assessment_of(r, snap) if snap else self.round_assessment(round_id)
        if r.get("capture_mode") == "batch" or r["assessment"]["health"]["status"] == health.COUNT_ONLY:
            if r.get("capture_mode") == "batch":
                for f in r["fish"]:  # batch fish are counted, never screened (v1.1.0 rows included)
                    f["status"], f["reasons"] = health.COUNTED, [health.BATCH_NOTE]
            r["tech_health"] = None  # count-only rounds carry no health verdict (stored v1.1.0 values kept in DB)
        return r

    @staticmethod
    def _assessment_of(r, snapshot_json):
        """A stored snapshot, shown count-only for batch rounds so v1.1.0 batch rounds never raise health alerts."""
        a = json.loads(snapshot_json)
        return health.count_only_assessment(a) if r.get("capture_mode") == "batch" else health.split_counts(a)

    def update_round(self, round_id, data):
        r = self._round_row(round_id)
        if r["status"] != "draft":
            raise Invalid("A completed round cannot be edited.")
        values = {k: data[k] for k in ("sampled_at", "days_of_culture", "fish_count_n", "capture_condition", "notes")
                  if k in data}
        self.db.update("rounds", round_id, values)
        return self.get_round(round_id)

    def delete_round(self, round_id):
        with self._round_lock:
            r = self._round_row(round_id)
            if r["status"] != "draft":
                raise Invalid("Only a draft round can be deleted.")
            shutil.rmtree(self._round_dir(round_id), ignore_errors=True)
            self.db.run("DELETE FROM rounds WHERE id = ?", (round_id,))

    def complete_round(self, round_id):
        with self._round_lock:
            r = self._round_row(round_id)
            if r["status"] != "draft":
                raise Invalid("This round is already completed.")
            assessment = self.round_assessment(round_id)
            self.db.update("rounds", round_id, {"status": "completed", "completed_at": time.time(),
                                                "snapshot_json": json.dumps(assessment)})
            return self.get_round(round_id)

    def set_round_assessment(self, round_id, tech_health, tech_readiness, user):
        self._round_row(round_id)
        if tech_health and tech_health not in HEALTH_LABELS:
            raise Invalid("Unknown health status.")
        if tech_readiness and tech_readiness not in READY_LABELS:
            raise Invalid("Unknown readiness status.")
        self.db.update("rounds", round_id, {"tech_health": tech_health or None,
                                            "tech_readiness": tech_readiness or None, "tech_by": user})
        return self.get_round(round_id)

    # ------------------------------------------------------------------ fish
    def _next_fish_code(self, round_id):
        """Next F<nn> code for single fish, independent of batch fish codes and resilient to deletions."""
        rows = self.db.all("SELECT code FROM fish WHERE round_id = ?", (round_id,))
        nums = []
        for row in rows:
            m = FISH_CODE_RE.match(row["code"] or "")
            if m:
                nums.append(int(m.group(1)))
        return f"F{max(nums, default=0) + 1:02d}"

    def add_fish(self, round_id, data=None, source="real"):
        with self._round_lock:
            r = self._round_row(round_id)
            if r["status"] != "draft":
                raise Invalid("Fish can only be added to a draft round.")
            if r.get("capture_mode") == "batch":  # a batch round's fish come from its batch photos, so the count stays true
                raise Invalid("This round counts fish from batch photos. Use a Single fish round to add fish by hand.")
            data = data or {}
            code = data.get("code") or self._next_fish_code(round_id)
            fid = self.db.insert("fish", {"round_id": round_id, "code": code,
                                          "scale_weight_g": data.get("scale_weight_g"),
                                          "ruler_length_cm": data.get("ruler_length_cm"), "source": source,
                                          "status": health.UNSCREENED})
            return self.get_fish(fid)

    def get_fish(self, fish_id):
        f = self.db.one("SELECT * FROM fish WHERE id = ?", (fish_id,))
        if not f:
            raise NotFound("Fish not found")
        return self._fish_view(f)

    def update_fish(self, fish_id, data):
        f = self.db.one("SELECT f.*, r.status AS round_status FROM fish f JOIN rounds r ON r.id = f.round_id "
                        "WHERE f.id = ?", (fish_id,))
        if not f:
            raise NotFound("Fish not found")
        if f["round_status"] != "draft":
            raise Invalid("A completed round cannot be edited.")
        values = {}
        for k in ("code", "scale_weight_g", "ruler_length_cm"):
            if k in data:
                v = data[k]
                if k != "code" and v not in (None, ""):
                    v = float(v)
                    if v <= 0:
                        raise Invalid("Weight and length must be positive.")
                values[k] = None if v == "" else v
        self.db.update("fish", fish_id, values)
        if f["source"] == "real":
            self._derive(fish_id)  # weight, length and K now come from these manual values
        return self.get_fish(fish_id)

    def _fish_is_batch_origin(self, fish_id, capture_mode=None, photos=None):
        """True when a fish belongs to a batch round or has a current batch-origin photo."""
        if capture_mode == "batch":
            return True
        if photos is None:
            photos = self.db.all("SELECT result_json FROM photos WHERE fish_id = ? AND current = 1", (fish_id,))
        return any(json.loads(p.get("result_json") or "{}").get("batch") for p in photos)

    def delete_fish(self, fish_id):
        with self._round_lock:
            f = self.db.one("SELECT f.id, f.round_id, r.status, r.capture_mode FROM fish f "
                            "JOIN rounds r ON r.id = f.round_id WHERE f.id = ?", (fish_id,))
            if not f:
                raise NotFound("Fish not found")
            if f["status"] != "draft":
                raise Invalid("A completed round cannot be edited.")
            if self._fish_is_batch_origin(fish_id, f.get("capture_mode")):
                # The shared photo still shows its number: remove the whole group/batch photo instead.
                raise Invalid("Fish in a batch photo are removed with their batch photo. Delete the batch instead.")
            self.db.run("DELETE FROM fish WHERE id = ?", (fish_id,))

    def _fish_view(self, f):
        f = dict(f)
        f["reasons"] = json.loads(f.pop("reasons_json") or "[]")
        photos = self.db.all("SELECT * FROM photos WHERE fish_id = ? AND current = 1 ORDER BY side", (f["id"],))
        rnd = self.db.one("SELECT capture_mode FROM rounds WHERE id = ?", (f["round_id"],)) or {}
        batch_round = rnd.get("capture_mode") == "batch" or any(
            json.loads(p.get("result_json") or "{}").get("batch") for p in photos)
        f["photos"] = [self._photo_view(p, batch_round) for p in photos]
        if batch_round:
            # Counted, never screened: no lesion class or technician lesion review in the view (v1.1.0 rows are kept
            # as stored); the segmenter confidence is in photo.batch.
            f.update({"status": health.COUNTED, "reasons": [health.BATCH_NOTE], "cls": None, "conf": None,
                      "tech_signs": None, "tech_note": None})
        return f

    @staticmethod
    def _counted_annotation(res):
        """True when a batch-round photo's annotation is a count-only drawing (not a v1.1.0 screening overlay)."""
        return ((res or {}).get("batch") or {}).get("status") == pipeline.STATUS_COUNTED

    @classmethod
    def _photo_view(cls, p, batch_round=False):
        res = json.loads(p.get("result_json") or "{}")
        batch = res.get("batch")
        annotated = bool(p.get("annotated_path"))
        if batch or batch_round:  # read as Tilapia / Counted, without v1.1.0 screening results, notes or overlays
            annotated = annotated and cls._counted_annotation(res)
            if batch:
                batch = {**batch, "cls": pipeline.BATCH_CLASS, "conf": batch.get("seg_conf"),
                         "status": pipeline.STATUS_COUNTED}
            res = {**res, "top": None, "reasons": cls._batch_reasons(p)}
        return {"id": p["id"], "side": p["side"], "ok": bool(p["ok"]), "reasons": res.get("reasons", []),
                "top": res.get("top"), "length_cm": res.get("length_cm"), "quality": res.get("quality"),
                "board": res.get("board"), "outline_method": (res.get("outline") or {}).get("method"),
                "batch": batch, "capture": res.get("capture"), "inference_ms": res.get("inference_ms"),
                "url": f"/api/photos/{p['id']}/raw",
                "annotated_url": f"/api/photos/{p['id']}/annotated" if annotated else None}

    def _round_dir(self, round_id):
        d = self.settings.uploads_dir / f"round_{round_id}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def upload_photo(self, fish_id, side, data):
        side = (side or "").upper()
        if side not in SIDES:
            raise Invalid("Side must be A or B.")
        f = self.db.one("SELECT * FROM fish WHERE id = ?", (fish_id,))
        if not f:
            raise NotFound("Fish not found")
        r = self._round_row(f["round_id"])
        if r.get("capture_mode") == "batch":  # a single-fish photo would screen a counted fish
            raise Invalid("This round takes batch photos only. Use a Single fish round for lesion screening.")
        if self._fish_is_batch_origin(fish_id, r.get("capture_mode")):
            raise Invalid("Cannot upload a single-fish photo onto a batch-counted fish.")
        if r["status"] != "draft":
            raise Invalid("A completed round cannot be edited.")
        try:
            img = quality.load(data)
        except Exception as exc:
            raise Invalid("That file is not a readable photo.") from exc
        with self._pending_photo(r["id"], f"fish{fish_id}_{side}", img) as pend:
            result = pipeline.process_photo(img, pend.t, self.screener, pend.ann_tmp)
            with self._round_lock:
                self._check_not_restored(pend.gen)
                now = self.db.one("SELECT r.status FROM fish f JOIN rounds r ON r.id = f.round_id WHERE f.id = ?",
                                  (fish_id,))
                if not now:
                    raise Invalid("This fish was removed while the photo was being processed.")
                if now["status"] != "draft":
                    raise Invalid("A completed round cannot be edited.")
                ann = pend.place_annotation(result["annotated"])
                with self.db.transaction():
                    self.db.run("UPDATE photos SET current = 0 WHERE fish_id = ? AND side = ?", (fish_id, side))
                    pid = self.db.insert("photos", {
                        "fish_id": fish_id, "side": side, "path": str(pend.raw), "annotated_path": ann,
                        "ok": int(result["ok"]), "result_json": json.dumps({**result, "annotated": bool(ann)})})
                    fish = self.reprocess_fish(fish_id)
                pend.keep = True
                photo = self._photo_view(self.db.one("SELECT * FROM photos WHERE id = ?", (pid,)))
                return {"photo": photo, "fish": fish}

    # ------------------------------------------------------------------ batch photo & Smart Capture
    @property
    def segmenter(self):
        """The batch segmenter, loaded on the first batch/capture photo so single-fish use never pays for it."""
        if self._segmenter is None:
            from .vision.segmentation import Segmenter

            self._segmenter = Segmenter(self.settings.seg_weights)
        return self._segmenter

    def segmenter_info(self):
        """Metadata about the batch segmentation model without eagerly loading PyTorch weights."""
        if self._segmenter is not None:
            if hasattr(self._segmenter, "info"):
                return self._segmenter.info()
            return {"name": getattr(self._segmenter, "name", "segmenter"),
                    "available": bool(getattr(self._segmenter, "available", False)),
                    "error": getattr(self._segmenter, "error", None), "path": None}
        path = self.settings.seg_weights
        exists = bool(path and Path(path).exists())
        return {
            "name": Path(path).stem if path else "none",
            "available": exists,
            "error": None if exists else f"Weights not found: {path}",
            "path": str(path) if path else None,
        }

    def _batch_photo_rows(self, round_id):
        rows = self.db.all("SELECT p.* FROM photos p JOIN fish f ON f.id = p.fish_id "
                           "WHERE f.round_id = ? AND p.current = 1 ORDER BY p.id", (round_id,))
        out = []
        for p in rows:
            batch = json.loads(p.get("result_json") or "{}").get("batch")
            if batch:
                out.append((p, batch))
        return out

    def _batches(self, round_id):
        """One entry per batch photo of a round, oldest first, merged with live batch_checks (hand_count)."""
        checks = {
            row["batch_id"]: row
            for row in self.db.all("SELECT * FROM batch_checks WHERE round_id = ?", (round_id,))
        }
        groups = {}
        for p, b in self._batch_photo_rows(round_id):
            res = json.loads(p.get("result_json") or "{}")
            bid = str(b["id"])
            chk = checks.get(bid)
            # v1.1.0 batches were drawn with screening colours (status Healthy/Flagged): show their raw photo instead.
            counted = self._counted_annotation({"batch": b})
            g = groups.setdefault(bid, {
                "id": bid,
                "n": b["n"],
                "raw_url": f"/api/photos/{p['id']}/raw",
                "annotated_url": f"/api/photos/{p['id']}/annotated"
                if p.get("annotated_path") and counted else None,
                "fish_count": 0,
                "reasons": self._batch_reasons(p),
                "inference_ms": res.get("inference_ms"),
                "system_count": chk["system_count"] if chk else b.get("fish_count"),
                "hand_count": chk["hand_count"] if chk else None,
                "note": chk["note"] if chk else None,
            })
            g["fish_count"] += 1
        for g in groups.values():
            if g["system_count"] is None:
                g["system_count"] = g["fish_count"]
        return sorted(groups.values(), key=lambda g: g["n"])

    @staticmethod
    def _batch_reasons(p):
        """Stored batch notes, minus the v1.1.0 screening notes (batch mode no longer screens)."""
        reasons = json.loads(p["result_json"]).get("reasons", [])
        return [x for x in reasons if isinstance(x, str) and "not screened" not in x and "Screening model" not in x]

    @staticmethod
    def _batch_fish_result(result, f, batch):
        """Per-fish photo result in the single-photo shape. Batch mode counts only: no screening top, so the fish
        never gets a lesion class; the tilapia identification lives in the `batch` block."""
        return {"ok": True, "reasons": result["reasons"], "quality": result["quality"], "board": None,
                "outline": None, "detections": [], "top": None,
                "length_cm": None, "area_cm2": None, "annotated": result["annotated"],
                "inference_ms": result.get("inference_ms"),
                "batch": {**batch, "index": f["index"], "box": f["box"], "seg_conf": f["seg_conf"],
                          "cls": pipeline.BATCH_CLASS, "conf": f["seg_conf"], "status": pipeline.STATUS_COUNTED,
                          "fish_count": result["fish_count"]}}

    def _unlink_upload(self, path, round_id):
        """Remove a stored photo, but only inside this round's own folder (paths can come from a restored backup)."""
        if not path:
            return
        p = Path(path).resolve()
        if p.is_relative_to((self.settings.uploads_dir / f"round_{round_id}").resolve()):
            p.unlink(missing_ok=True)

    def _drop_fish(self, fish_id):
        self.db.run("DELETE FROM fish WHERE id = ?", (fish_id,))

    def _check_batch_round(self, round_id):
        r = self._round_row(round_id)
        if r["status"] != "draft":
            raise Invalid("A completed round cannot be edited.")
        if r.get("capture_mode") not in ("batch", "auto"):
            raise Invalid("This round takes single-fish photos.")

    def _check_auto_round(self, round_id):
        r = self._round_row(round_id)
        if r["status"] != "draft":
            raise Invalid("A completed round cannot be edited.")
        if r.get("capture_mode") != "auto":
            raise Invalid("This round does not use auto-detect capture.")

    def _insert_batch_check(self, round_id, batch_id, system_count):
        self.db.run(
            "INSERT INTO batch_checks (round_id, batch_id, system_count, hand_count, note, updated_at) "
            "VALUES (?, ?, ?, NULL, NULL, ?) "
            "ON CONFLICT(round_id, batch_id) DO UPDATE SET system_count = excluded.system_count, "
            "updated_at = excluded.updated_at",
            (round_id, str(batch_id), int(system_count), time.time()),
        )

    def _reserve_stamp(self, round_id, prefix):
        """Reserve a unique millisecond stamp and raw path under `_round_lock`."""
        taken = {b["id"] for b in self._batches(round_id)}
        # Also avoid colliding with single-fish capture ids in this round
        for p in self.db.all("SELECT p.result_json FROM photos p JOIN fish f ON f.id = p.fish_id "
                             "WHERE f.round_id = ? AND p.current = 1", (round_id,)):
            cap = json.loads(p.get("result_json") or "{}").get("capture")
            if cap and cap.get("id"):
                taken.add(str(cap["id"]))
        d = self._round_dir(round_id)
        stamp = max(int(time.time() * 1000), self._last_stamp + 1)
        while (
            str(stamp) in taken
            or (d / f"{prefix}_{stamp}.jpg").exists()
            or (d / f"batch_{stamp}.jpg").exists()
            or (d / f"capture_{stamp}.jpg").exists()
            or (d / f"auto_{stamp}.jpg").exists()
        ):
            stamp += 1
        self._last_stamp = stamp  # a switch reserves an id without writing a photo, so files alone cannot tell
        return stamp, d / f"{prefix}_{stamp}.jpg", d / f"{prefix}_{stamp}_annotated.jpg"

    def upload_batch_photo(self, round_id, data):
        """Batch photo: every tilapia found becomes a fish of this round (code B<n>-<index>).

        The batch id and file names are reserved under the round lock; inference runs without it; the fish are
        written under it again after re-checking that the round is still an open batch/auto round.
        """
        self._check_batch_round(round_id)
        try:
            img = quality.load(data)
        except Exception as exc:
            raise Invalid("That file is not a readable photo.") from exc
        with self._round_lock:
            self._check_batch_round(round_id)
            stamp, raw, ann = self._reserve_stamp(round_id, "batch")
            if not cv2.imwrite(str(raw), img, [cv2.IMWRITE_JPEG_QUALITY, 90]):
                raise Invalid("The photo could not be saved.")
            gen = self._restore_gen
            t = self.thresholds()
        pending = self.settings.data_dir / ".pending"
        pending.mkdir(parents=True, exist_ok=True)
        ann_tmp = pending / f"round{round_id}_batch_{stamp}_{threading.get_ident()}_annotated.jpg"

        def discard():
            if self._restore_gen != gen:  # the files left with the replaced photos folder; never touch restored ones
                return
            self._unlink_upload(raw, round_id)
            self._unlink_upload(ann, round_id)

        try:
            result = pipeline.process_batch_photo(img, t, self.segmenter, ann_tmp, seg_conf=t.batch_seg_conf)
        except Exception:
            ann_tmp.unlink(missing_ok=True)
            discard()
            raise
        fids = []
        with self._round_lock:
            try:
                if self._restore_gen != gen:
                    raise Invalid("A backup was restored while the photo was being processed. Upload it again.")
                try:  # completed or deleted while the photo was being screened
                    self._check_batch_round(round_id)
                except NotFound as exc:
                    raise Invalid("The round was deleted while the photo was being processed.") from exc
                has_ann = False
                if result["annotated"] and result["fish"] and ann_tmp.exists():
                    ann_tmp.replace(ann)
                    has_ann = True
                result_store = {**result, "annotated": has_ann}
                batch = {"id": str(stamp), "n": max((b["n"] for b in self._batches(round_id)), default=0) + 1}
                for f in result["fish"]:
                    fid = self.db.insert("fish", {"round_id": round_id, "code": f"B{batch['n']}-{f['index']:02d}",
                                                  "source": "real", "status": health.UNSCREENED})
                    fids.append(fid)
                    self.db.insert("photos", {"fish_id": fid, "side": "A", "path": str(raw),
                                              "annotated_path": str(ann) if has_ann else None, "ok": 1,
                                              "result_json": json.dumps(self._batch_fish_result(result_store, f, batch))})
                    self.reprocess_fish(fid)
                if fids:
                    self._insert_batch_check(round_id, batch["id"], result["fish_count"])
            except Exception:
                for fid in fids:
                    self._drop_fish(fid)
                discard()
                raise
            finally:
                ann_tmp.unlink(missing_ok=True)
            if not fids:  # nothing refers to the photo: do not keep it
                discard()
            summary = {k: result[k] for k in ("fish_count", "fish", "reasons", "quality", "inference_ms")}
            view = next((b for b in self._batches(round_id) if b["id"] == batch["id"]), None)
            return {"batch": {**summary, "id": batch["id"], "n": batch["n"],
                              "system_count": view["system_count"] if view else result["fish_count"],
                              "hand_count": view["hand_count"] if view else None,
                              "note": view["note"] if view else None,
                              "annotated_url": view["annotated_url"] if view else None,
                              "raw_url": view["raw_url"] if view else None},
                    "round": self.get_round(round_id)}

    def capture_photo(self, round_id, data, force_mode="auto"):
        """Smart auto-detect capture: routes to none, single (Side A), or batch (2+ fish)."""
        if force_mode not in ("auto", "single", "batch"):
            raise Invalid("force_mode must be auto, single, or batch.")
        self._check_auto_round(round_id)
        try:
            img = quality.load(data)
        except Exception as exc:
            raise Invalid("That file is not a readable photo.") from exc
        with self._round_lock:
            self._check_auto_round(round_id)
            stamp, raw, ann = self._reserve_stamp(round_id, "capture")
            if not cv2.imwrite(str(raw), img, [cv2.IMWRITE_JPEG_QUALITY, 90]):
                raise Invalid("The photo could not be saved.")
            gen = self._restore_gen
            t = self.thresholds()

        pending = self.settings.data_dir / ".pending"
        pending.mkdir(parents=True, exist_ok=True)
        ann_tmp = pending / f"round{round_id}_capture_{stamp}_{threading.get_ident()}_annotated.jpg"

        def discard():
            if self._restore_gen != gen:
                return
            self._unlink_upload(raw, round_id)
            self._unlink_upload(ann, round_id)

        try:
            cap = pipeline.process_capture(img, t, self.segmenter, self.screener, ann_tmp,
                                           seg_conf=t.batch_seg_conf, force_mode=force_mode)
        except Exception:
            ann_tmp.unlink(missing_ok=True)
            discard()
            raise

        fids = []
        with self._round_lock:
            try:
                if self._restore_gen != gen:
                    raise Invalid("A backup was restored while the photo was being processed. Upload it again.")
                try:
                    self._check_auto_round(round_id)
                except NotFound as exc:
                    raise Invalid("The round was deleted while the photo was being processed.") from exc

                mode = cap["detected_mode"]
                if mode == "none":
                    discard()
                    return {
                        "detected_mode": "none",
                        "capture_id": None,
                        "forced": cap["forced"],
                        "route_reason": cap.get("route_reason"),
                        "inference_ms": cap["inference_ms"],
                        "quality": cap["quality"],
                        "reasons": cap["reasons"],
                        "tips": cap["tips"],
                        "fish": None,
                        "photo": None,
                        "batch": None,
                        "round": self.get_round(round_id),
                    }

                if mode == "single":
                    res = cap["single"]
                    has_ann = False
                    if res["annotated"] and ann_tmp.exists():
                        ann_tmp.replace(ann)
                        has_ann = True
                    res_store = {**res, "annotated": has_ann, "capture": {"id": str(stamp), "mode": "single"}}
                    code = self._next_fish_code(round_id)
                    fid = self.db.insert("fish", {"round_id": round_id, "code": code,
                                                  "source": "real", "status": health.UNSCREENED})
                    fids.append(fid)
                    pid = self.db.insert("photos", {
                        "fish_id": fid, "side": "A", "path": str(raw),
                        "annotated_path": str(ann) if has_ann else None,
                        "ok": int(res["ok"]), "result_json": json.dumps(res_store),
                    })
                    fish_view = self.reprocess_fish(fid)
                    photo_view = self._photo_view(self.db.one("SELECT * FROM photos WHERE id = ?", (pid,)))
                    return {
                        "detected_mode": "single",
                        "capture_id": str(stamp),
                        "forced": cap["forced"],
                        "route_reason": cap.get("route_reason"),
                        "inference_ms": cap["inference_ms"],
                        "quality": cap["quality"],
                        "reasons": cap["reasons"],
                        "tips": [],
                        "fish": fish_view,
                        "photo": photo_view,
                        "batch": None,
                        "round": self.get_round(round_id),
                    }

                # mode == "batch"
                result = cap["batch"]
                has_ann = False
                if result["annotated"] and result["fish"] and ann_tmp.exists():
                    ann_tmp.replace(ann)
                    has_ann = True
                result_store = {**result, "annotated": has_ann}
                batch = {"id": str(stamp), "n": max((b["n"] for b in self._batches(round_id)), default=0) + 1}
                for f in result["fish"]:
                    fid = self.db.insert("fish", {"round_id": round_id, "code": f"B{batch['n']}-{f['index']:02d}",
                                                  "source": "real", "status": health.UNSCREENED})
                    fids.append(fid)
                    self.db.insert("photos", {"fish_id": fid, "side": "A", "path": str(raw),
                                              "annotated_path": str(ann) if has_ann else None, "ok": 1,
                                              "result_json": json.dumps(self._batch_fish_result(result_store, f, batch))})
                    self.reprocess_fish(fid)
                if fids:
                    self._insert_batch_check(round_id, batch["id"], result["fish_count"])
                else:
                    discard()
                summary = {k: result[k] for k in ("fish_count", "fish", "reasons", "quality", "inference_ms")}
                view = next((b for b in self._batches(round_id) if b["id"] == batch["id"]), None)
                return {
                    "detected_mode": "batch",
                    "capture_id": batch["id"],
                    "forced": cap["forced"],
                    "route_reason": cap.get("route_reason"),
                    "inference_ms": cap["inference_ms"],
                    "quality": cap["quality"],
                    "reasons": cap["reasons"],
                    "tips": [],
                    "fish": None,
                    "photo": None,
                    "batch": {
                        **summary, "id": batch["id"], "n": batch["n"],
                        "system_count": view["system_count"] if view else result["fish_count"],
                        "hand_count": view["hand_count"] if view else None,
                        "note": view["note"] if view else None,
                        "annotated_url": view["annotated_url"] if view else None,
                        "raw_url": view["raw_url"] if view else None,
                    },
                    "round": self.get_round(round_id),
                }
            except Exception:
                for fid in fids:
                    self._drop_fish(fid)
                discard()
                raise
            finally:
                ann_tmp.unlink(missing_ok=True)

    # ------------------------------------------------------------------ automatic capture and one-tap switches
    @contextmanager
    def _pending_photo(self, round_id, prefix, img=None, raw=None):
        """Files of one photo being processed, safe against a restore, a delete or a completion in the meantime.

        The raw photo is written under the round lock (or `raw`, a stored one, is reused); the annotation is drawn
        in data_dir/.pending, outside the uploads folder a restore replaces. Unless the caller sets `keep`, the
        files made here are removed again, but never once a restore has swapped the folder.
        """
        with self._round_lock:
            if self._round_row(round_id)["status"] != "draft":
                raise Invalid("A completed round cannot be edited.")
            stamp, new_raw, ann = self._reserve_stamp(round_id, prefix)
            gen = self._restore_gen
            t = self.thresholds()
            if img is not None and not cv2.imwrite(str(new_raw), img, [cv2.IMWRITE_JPEG_QUALITY, 90]):
                raise Invalid("The photo could not be saved.")
        pending = self.settings.data_dir / ".pending"
        pending.mkdir(parents=True, exist_ok=True)
        pend = _Pending(stamp=stamp, raw=new_raw if img is not None else raw, ann=ann, gen=gen, t=t,
                        ann_tmp=pending / f"round{round_id}_{prefix}_{stamp}_{threading.get_ident()}_annotated.jpg")
        try:
            yield pend
        finally:
            pend.ann_tmp.unlink(missing_ok=True)
            if not pend.keep:
                with self._round_lock:
                    if self._restore_gen == gen:
                        if img is not None:
                            self._unlink_upload(new_raw, round_id)
                        if pend.placed:
                            self._unlink_upload(ann, round_id)

    def _check_not_restored(self, gen):
        if self._restore_gen != gen:
            raise Invalid("A backup was restored while the photo was being processed. Upload it again.")

    def _check_open_auto_round(self, round_id, not_auto="This round uses a fixed capture mode."):
        r = self._round_row(round_id)
        if r["status"] != "draft":
            raise Invalid("A completed round cannot be edited.")
        if r.get("capture_mode") != "auto":
            raise Invalid(not_auto)

    def _check_switchable(self, round_id):
        self._check_open_auto_round(round_id, "Mode switching is only available in automatic capture rounds.")

    def _insert_batch_fish(self, round_id, result, stamp, raw, ann):
        """Every fish of a batch photo, plus its system count. Call inside a transaction, under the round lock."""
        batch = {"id": str(stamp), "n": max((b["n"] for b in self._batches(round_id)), default=0) + 1}
        stored = {**result, "annotated": bool(ann)}
        for f in result["fish"]:
            fid = self.db.insert("fish", {"round_id": round_id, "code": f"B{batch['n']}-{f['index']:02d}",
                                          "source": "real", "status": health.UNSCREENED})
            self.db.insert("photos", {"fish_id": fid, "side": "A", "path": str(raw), "annotated_path": ann, "ok": 1,
                                      "result_json": json.dumps(self._batch_fish_result(stored, f, batch))})
            self.reprocess_fish(fid)
        if result["fish"]:
            self._insert_batch_check(round_id, batch["id"], result["fish_count"])
        return batch

    def _insert_single_fish(self, round_id, result, stamp, raw, ann):
        """One screened fish with this photo as Side A. Call inside a transaction, under the round lock."""
        fid = self.db.insert("fish", {"round_id": round_id, "code": self._next_fish_code(round_id),
                                      "source": "real", "status": health.UNSCREENED})
        stored = {**result, "annotated": bool(ann), "capture": {"id": str(stamp), "mode": "single"}}
        self.db.insert("photos", {"fish_id": fid, "side": "A", "path": str(raw), "annotated_path": ann,
                                  "ok": int(result["ok"]), "result_json": json.dumps(stored)})
        return self.reprocess_fish(fid)

    def _batch_payload(self, round_id, result, batch):
        view = next((b for b in self._batches(round_id) if b["id"] == batch["id"]), None) or {}
        return {**{k: result[k] for k in ("fish_count", "fish", "reasons", "quality", "inference_ms")},
                "id": batch["id"], "n": batch["n"], "system_count": view.get("system_count", result["fish_count"]),
                **{k: view.get(k) for k in ("hand_count", "note", "annotated_url", "raw_url")}}

    def upload_auto_photo(self, round_id, data):
        """Automatic capture: decide single fish vs. batch photo on one decoded image and save the winning mode."""
        self._check_open_auto_round(round_id)
        try:
            img = quality.load(data)
        except Exception as exc:
            raise Invalid("That file is not a readable photo.") from exc
        with self._pending_photo(round_id, "auto", img) as pend:
            res = pipeline.process_auto_photo(img, pend.t, self.screener, self.segmenter, pend.ann_tmp,
                                              seg_conf=pend.t.batch_seg_conf)
            result = res[res["mode"]]
            with self._round_lock:
                self._check_not_restored(pend.gen)
                try:  # completed or deleted while the photo was being processed
                    self._check_open_auto_round(round_id)
                except NotFound as exc:
                    raise Invalid("The round was deleted while the photo was being processed.") from exc
                if res["mode"] == "single":
                    ann = pend.place_annotation(result["annotated"])
                    with self.db.transaction():
                        fish = self._insert_single_fish(round_id, result, pend.stamp, pend.raw, ann)
                    pend.keep = True
                    return {"mode": "single", "fish": fish, "round": self.get_round(round_id)}
                ann = pend.place_annotation(result["annotated"] and result["fish"])
                with self.db.transaction():
                    batch = self._insert_batch_fish(round_id, result, pend.stamp, pend.raw, ann)
                pend.keep = bool(result["fish"])  # nothing refers to a photo without fish: do not keep it
                return {"mode": "batch", "batch": self._batch_payload(round_id, result, batch),
                        "round": self.get_round(round_id)}

    def _stored_round_photo(self, path, round_id):
        """(path, image) of a photo already saved in this round's own folder."""
        p = Path(path).resolve() if path else None
        if not p or not p.is_relative_to((self.settings.uploads_dir / f"round_{round_id}").resolve()) or not p.is_file():
            raise Invalid("Saved raw photo is missing.")
        try:
            return p, quality.load(p)
        except Exception as exc:
            raise Invalid("The saved photo could not be read.") from exc

    def _fish_state(self, round_id, fish_ids, batch_id=None):
        """What a switch would replace. Compared before and after inference so nothing added meanwhile is lost."""
        marks = ",".join("?" * len(fish_ids))
        fish = self.db.all(f"SELECT id, scale_weight_g, ruler_length_cm, tech_signs, tech_note FROM fish "
                           f"WHERE id IN ({marks}) ORDER BY id", tuple(fish_ids))
        photos = self.db.all(f"SELECT id FROM photos WHERE fish_id IN ({marks}) ORDER BY id", tuple(fish_ids))
        hand = self.db.one("SELECT hand_count, note FROM batch_checks WHERE round_id = ? AND batch_id = ?",
                           (round_id, batch_id)) if batch_id else None
        return fish, photos, hand

    def _photo_paths(self, fish_ids):
        marks = ",".join("?" * len(fish_ids))
        rows = self.db.all(f"SELECT path, annotated_path FROM photos WHERE fish_id IN ({marks})", tuple(fish_ids))
        return {p for r in rows for p in (r["path"], r["annotated_path"]) if p}

    def _unlink_if_unreferenced(self, paths, round_id):
        for path in paths:
            if not self.db.one("SELECT 1 FROM photos WHERE path = ? OR annotated_path = ? LIMIT 1", (path, path)):
                self._unlink_upload(path, round_id)

    def _recheck_switch(self, pend, round_id, fish_ids, before, batch_id=None):
        self._check_not_restored(pend.gen)
        try:
            self._check_switchable(round_id)
        except NotFound as exc:
            raise Invalid("The round was deleted while the photo was being processed.") from exc
        if self._fish_state(round_id, fish_ids, batch_id) != before:
            raise Conflict("This photo changed while it was being processed. Try again.")

    def switch_fish_to_batch(self, fish_id):
        """One tap in a draft auto round: count a single fish's Side A photo as a batch photo instead."""
        with self._round_lock:
            f = self.db.one("SELECT round_id FROM fish WHERE id = ?", (fish_id,))
            if not f:
                raise NotFound("Fish not found")
            round_id = f["round_id"]
            self._check_switchable(round_id)
            if self._fish_is_batch_origin(fish_id):
                raise Invalid("This fish is already part of a batch photo.")
            side_a = self.db.one("SELECT path FROM photos WHERE fish_id = ? AND side = 'A' AND current = 1 "
                                 "ORDER BY id DESC LIMIT 1", (fish_id,))
            if not side_a:
                raise Invalid("No Side A photo found to switch to batch.")
            raw, img = self._stored_round_photo(side_a["path"], round_id)
            before = self._fish_state(round_id, [fish_id])
            gen = self._restore_gen
        with self._pending_photo(round_id, "batch", raw=raw) as pend:
            self._check_not_restored(gen)
            result = pipeline.process_batch_photo(img, pend.t, self.segmenter, pend.ann_tmp,
                                                  seg_conf=pend.t.batch_seg_conf)
            with self._round_lock:
                self._recheck_switch(pend, round_id, [fish_id], before)
                if not result["fish"]:  # keep the single fish exactly as it was
                    raise Invalid("No multiple tilapia found in that photo to switch to batch.")
                old_paths = self._photo_paths([fish_id])
                ann = pend.place_annotation(result["annotated"])
                with self.db.transaction():
                    self._drop_fish(fish_id)
                    batch = self._insert_batch_fish(round_id, result, pend.stamp, raw, ann)
                pend.keep = True
                self._unlink_if_unreferenced(old_paths, round_id)
                return {"mode": "batch", "batch": self._batch_payload(round_id, result, batch),
                        "round": self.get_round(round_id)}

    def switch_batch_to_single(self, round_id, batch_id):
        """One tap in a draft auto round: screen a batch photo as one fish instead."""
        bid = str(batch_id)
        if not BATCH_ID_RE.match(bid):
            raise NotFound("Batch photo not found")
        with self._round_lock:
            self._check_switchable(round_id)
            rows = [p for p, b in self._batch_photo_rows(round_id) if str(b["id"]) == bid]
            if not rows:
                raise NotFound("Batch photo not found")
            raw, img = self._stored_round_photo(rows[0]["path"], round_id)
            fish_ids = [p["fish_id"] for p in rows]
            before = self._fish_state(round_id, fish_ids, bid)
            gen = self._restore_gen
        with self._pending_photo(round_id, "auto", raw=raw) as pend:
            self._check_not_restored(gen)
            result = pipeline.process_photo(img, pend.t, self.screener, pend.ann_tmp)
            with self._round_lock:
                self._recheck_switch(pend, round_id, fish_ids, before, bid)
                old_paths = self._photo_paths(fish_ids)
                ann = pend.place_annotation(result["annotated"])
                with self.db.transaction():
                    for fid in fish_ids:
                        self._drop_fish(fid)
                    self.db.run("DELETE FROM batch_checks WHERE round_id = ? AND batch_id = ?", (round_id, bid))
                    fish = self._insert_single_fish(round_id, result, pend.stamp, raw, ann)
                pend.keep = True
                self._unlink_if_unreferenced(old_paths, round_id)
                return {"mode": "single", "fish": fish, "round": self.get_round(round_id)}

    def _find_capture(self, round_id, capture_id):
        """Locate an existing single or batch capture in `round_id` by its capture_id."""
        cid = str(capture_id)
        batch_rows = [(p, b) for p, b in self._batch_photo_rows(round_id) if str(b["id"]) == cid]
        if batch_rows:
            return {
                "kind": "batch",
                "fish_ids": [p["fish_id"] for p, _ in batch_rows],
                "raw_path": batch_rows[0][0]["path"],
                "ann_path": batch_rows[0][0]["annotated_path"],
                "batch_n": batch_rows[0][1]["n"],
            }
        rows = self.db.all(
            "SELECT p.*, f.id AS fid FROM photos p JOIN fish f ON f.id = p.fish_id "
            "WHERE f.round_id = ? AND p.current = 1 AND p.side = 'A' ORDER BY p.id",
            (round_id,),
        )
        for p in rows:
            res = json.loads(p.get("result_json") or "{}")
            cap = res.get("capture")
            if cap and str(cap.get("id")) == cid:
                has_b = bool(self.db.one(
                    "SELECT 1 FROM photos WHERE fish_id = ? AND side = 'B' AND current = 1", (p["fid"],)
                ))
                return {
                    "kind": "single",
                    "fish_ids": [p["fid"]],
                    "raw_path": p["path"],
                    "ann_path": p["annotated_path"],
                    "has_side_b": has_b,
                }
        return None

    def reroute_capture(self, round_id, capture_id, target_mode):
        """Re-run a stored capture photo as 'single' or 'batch' without asking the operator to re-pick the file."""
        if target_mode not in ("single", "batch"):
            raise Invalid("Mode must be single or batch.")
        cid = str(capture_id)
        if not BATCH_ID_RE.match(cid):
            raise NotFound("Capture not found")

        with self._round_lock:
            r = self._round_row(round_id)
            if r["status"] != "draft":
                raise Invalid("A completed round cannot be edited.")
            if r.get("capture_mode") != "auto":
                raise Invalid("This round does not use auto-detect capture.")
            found = self._find_capture(round_id, cid)
            if not found:
                raise NotFound("Capture not found")
            if found["kind"] == target_mode:
                raise Invalid(f"This photo is already in {target_mode} mode.")
            if found["kind"] == "single" and target_mode == "batch" and found.get("has_side_b"):
                raise Conflict("Remove Side B first before switching to a group photo.")
            raw_path = Path(found["raw_path"]).resolve()
            round_root = (self.settings.uploads_dir / f"round_{round_id}").resolve()
            if not raw_path.is_relative_to(round_root) or not raw_path.is_file():
                raise NotFound("Stored photo file not found.")
            gen = self._restore_gen
            t = self.thresholds()
            old_fish_ids = list(found["fish_ids"])
            old_ann = found["ann_path"]
            old_kind = found["kind"]

        try:
            img = quality.load(raw_path)
        except Exception as exc:
            raise Invalid("The stored photo could not be read.") from exc

        pending = self.settings.data_dir / ".pending"
        pending.mkdir(parents=True, exist_ok=True)
        stamp_ann = int(time.time() * 1000)
        ann_tmp = pending / f"round{round_id}_reroute_{cid}_{threading.get_ident()}_annotated.jpg"
        ann_dest = self._round_dir(round_id) / f"capture_{cid}_{target_mode}_{stamp_ann}_annotated.jpg"

        try:
            cap = pipeline.process_capture(img, t, self.segmenter, self.screener, ann_tmp,
                                           seg_conf=t.batch_seg_conf, force_mode=target_mode)
        except Exception:
            ann_tmp.unlink(missing_ok=True)
            raise

        moved_ann = False
        with self._round_lock:
            try:
                if self._restore_gen != gen:
                    raise Invalid("A backup was restored while the photo was being re-processed.")
                try:
                    r_now = self._round_row(round_id)
                except NotFound as exc:
                    raise Invalid("The round was deleted while the photo was being re-processed.") from exc
                if r_now["status"] != "draft":
                    raise Invalid("A completed round cannot be edited.")
                still = self._find_capture(round_id, cid)
                if not still or still["kind"] != old_kind or sorted(still["fish_ids"]) != sorted(old_fish_ids):
                    raise Conflict("This capture changed while it was being re-processed.")
                if target_mode == "batch" and still.get("has_side_b"):
                    raise Conflict("Remove Side B first before switching to a group photo.")

                if cap["detected_mode"] == "none":
                    raise Invalid("No tilapia found in this photo for group photo mode.")

                if target_mode == "single":
                    res = cap["single"]
                    if res["annotated"] and ann_tmp.exists():
                        ann_tmp.replace(ann_dest)
                        moved_ann = True
                    res_store = {**res, "annotated": moved_ann, "capture": {"id": cid, "mode": "single"}}
                    with self.db.transaction():
                        for fid in old_fish_ids:
                            self._drop_fish(fid)
                        if old_kind == "batch":
                            self.db.run("DELETE FROM batch_checks WHERE round_id = ? AND batch_id = ?", (round_id, cid))
                        code = self._next_fish_code(round_id)
                        fid = self.db.insert("fish", {"round_id": round_id, "code": code,
                                                      "source": "real", "status": health.UNSCREENED})
                        pid = self.db.insert("photos", {
                            "fish_id": fid, "side": "A", "path": str(raw_path),
                            "annotated_path": str(ann_dest) if moved_ann else None,
                            "ok": int(res["ok"]), "result_json": json.dumps(res_store),
                        })
                        fish_view = self.reprocess_fish(fid)
                    if old_ann and Path(old_ann).resolve() != ann_dest.resolve():
                        self._unlink_upload(old_ann, round_id)
                    photo_view = self._photo_view(self.db.one("SELECT * FROM photos WHERE id = ?", (pid,)))
                    return {
                        "detected_mode": "single",
                        "capture_id": cid,
                        "forced": True,
                        "route_reason": None,
                        "inference_ms": cap["inference_ms"],
                        "quality": cap["quality"],
                        "reasons": cap["reasons"],
                        "tips": [],
                        "fish": fish_view,
                        "photo": photo_view,
                        "batch": None,
                        "round": self.get_round(round_id),
                    }

                # target_mode == "batch"
                result = cap["batch"]
                if result["annotated"] and result["fish"] and ann_tmp.exists():
                    ann_tmp.replace(ann_dest)
                    moved_ann = True
                result_store = {**result, "annotated": moved_ann}
                with self.db.transaction():
                    for fid in old_fish_ids:
                        self._drop_fish(fid)
                    if old_kind == "batch":
                        self.db.run("DELETE FROM batch_checks WHERE round_id = ? AND batch_id = ?", (round_id, cid))
                    batch = {"id": cid, "n": max((b["n"] for b in self._batches(round_id)), default=0) + 1}
                    for f in result["fish"]:
                        fid = self.db.insert("fish", {"round_id": round_id, "code": f"B{batch['n']}-{f['index']:02d}",
                                                      "source": "real", "status": health.UNSCREENED})
                        self.db.insert("photos", {"fish_id": fid, "side": "A", "path": str(raw_path),
                                                  "annotated_path": str(ann_dest) if moved_ann else None,
                                                  "ok": 1,
                                                  "result_json": json.dumps(self._batch_fish_result(result_store, f, batch))})
                        self.reprocess_fish(fid)
                    self._insert_batch_check(round_id, batch["id"], result["fish_count"])
                if old_ann and Path(old_ann).resolve() != ann_dest.resolve():
                    self._unlink_upload(old_ann, round_id)
                summary = {k: result[k] for k in ("fish_count", "fish", "reasons", "quality", "inference_ms")}
                view = next((b for b in self._batches(round_id) if b["id"] == batch["id"]), None)
                return {
                    "detected_mode": "batch",
                    "capture_id": batch["id"],
                    "forced": True,
                    "route_reason": None,
                    "inference_ms": cap["inference_ms"],
                    "quality": cap["quality"],
                    "reasons": cap["reasons"],
                    "tips": [],
                    "fish": None,
                    "photo": None,
                    "batch": {
                        **summary, "id": batch["id"], "n": batch["n"],
                        "system_count": view["system_count"] if view else result["fish_count"],
                        "hand_count": view["hand_count"] if view else None,
                        "note": view["note"] if view else None,
                        "annotated_url": view["annotated_url"] if view else None,
                        "raw_url": view["raw_url"] if view else None,
                    },
                    "round": self.get_round(round_id),
                }
            except Exception:
                if moved_ann and self._restore_gen == gen:
                    self._unlink_upload(ann_dest, round_id)
                raise
            finally:
                ann_tmp.unlink(missing_ok=True)

    def update_batch_check(self, round_id, batch_id, hand_count, note=_UNSET):
        """Record or clear the operator's hand count on a group photo (allowed on draft and completed rounds)."""
        bid = str(batch_id)
        if not BATCH_ID_RE.match(bid):
            raise NotFound("Batch photo not found")
        if hand_count is not None:
            if isinstance(hand_count, bool) or not isinstance(hand_count, int) or hand_count < 0 or hand_count > 10000:
                raise Invalid("Hand count must be a whole number between 0 and 10,000.")
        with self._round_lock:
            self._round_row(round_id)
            rows = [(p, b) for p, b in self._batch_photo_rows(round_id) if str(b["id"]) == bid]
            if not rows:
                raise NotFound("Batch photo not found")
            existing = self.db.one("SELECT * FROM batch_checks WHERE round_id = ? AND batch_id = ?", (round_id, bid))
            system_count = (
                existing["system_count"]
                if existing
                else int(rows[0][1].get("fish_count") or len(rows))
            )
            next_note = (existing["note"] if existing else None) if note is _UNSET else note
            now = time.time()
            self.db.run(
                "INSERT INTO batch_checks (round_id, batch_id, system_count, hand_count, note, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(round_id, batch_id) DO UPDATE SET hand_count = excluded.hand_count, "
                "note = excluded.note, updated_at = excluded.updated_at",
                (round_id, bid, system_count, hand_count, next_note, now),
            )
            chk = self.db.one("SELECT * FROM batch_checks WHERE round_id = ? AND batch_id = ?", (round_id, bid))
            return {"batch_check": chk, "round": self.get_round(round_id)}

    def delete_batch(self, round_id, batch_id):
        bid = str(batch_id)
        if not BATCH_ID_RE.match(bid):
            raise NotFound("Batch photo not found")
        with self._round_lock:
            r = self._round_row(round_id)
            if r["status"] != "draft":
                raise Invalid("A completed round cannot be edited.")
            rows = [(p, b) for p, b in self._batch_photo_rows(round_id) if str(b["id"]) == bid]
            if not rows:
                raise NotFound("Batch photo not found")
            for p, _ in rows:
                self._drop_fish(p["fish_id"])
            self.db.run("DELETE FROM batch_checks WHERE round_id = ? AND batch_id = ?", (round_id, bid))
            self._unlink_upload(rows[0][0]["path"], round_id)
            self._unlink_upload(rows[0][0]["annotated_path"], round_id)
            return self.get_round(round_id)

    def reprocess_fish(self, fish_id):
        """Merge the stored photo results of a fish and derive its status."""
        f = self.db.one("SELECT * FROM fish WHERE id = ?", (fish_id,))
        photos = self.db.all("SELECT * FROM photos WHERE fish_id = ? AND current = 1", (fish_id,))
        results = [json.loads(p["result_json"]) for p in photos]
        merged = pipeline.merge_sides(results)
        self.db.update("fish", fish_id, {"cls": merged["cls"], "conf": merged["conf"], "sides": merged["sides"],
                                         "length_cm": merged["length_cm"], "area_cm2": merged["area_cm2"]})
        if f["source"] == "real":
            self._derive(fish_id)
        return self.get_fish(fish_id)

    def _derive(self, fish_id, t=None, model=None):
        t = t or self.thresholds()
        model = model or self.active_weight_model()
        f = self.db.one("SELECT f.*, r.capture_mode FROM fish f JOIN rounds r ON r.id = f.round_id WHERE f.id = ?",
                        (fish_id,))
        # Photo length/area exist only on rounds from the sampling-board era; new rounds are measured by hand.
        w = weight.predict(model, f["length_cm"], f["area_cm2"])
        k = health.condition_factor(_first(f["scale_weight_g"], w), _first(f["ruler_length_cm"], f["length_cm"]))
        if self._fish_is_batch_origin(fish_id, f.get("capture_mode")):
            st = {"status": health.COUNTED, "reasons": [health.BATCH_NOTE]}
        else:
            st = health.fish_status(f["cls"], f["conf"], k, t)
        self.db.update("fish", fish_id, {"est_weight_g": round(w, 1) if w is not None else None,
                                         "k": round(k, 3) if k is not None else None,
                                         "status": st["status"], "reasons_json": json.dumps(st["reasons"])})

    def refresh_drafts(self):
        t, model = self.thresholds(), self.active_weight_model()
        for f in self.db.all("SELECT f.id FROM fish f JOIN rounds r ON r.id = f.round_id WHERE r.status = 'draft'"):
            self._derive(f["id"], t, model)

    def photo_file(self, photo_id, kind):
        p = self.db.one("SELECT p.*, r.capture_mode FROM photos p JOIN fish f ON f.id = p.fish_id "
                        "JOIN rounds r ON r.id = f.round_id WHERE p.id = ?", (photo_id,))
        if p and kind == "annotated":
            res = json.loads(p.get("result_json") or "{}")
            if (p.get("capture_mode") == "batch" or res.get("batch")) and not self._counted_annotation(res):
                raise NotFound("Photo not found")  # v1.1.0 batch screening overlay: batch photos show counts only
        path = p and (p["annotated_path"] if kind == "annotated" else p["path"])
        # Stored paths can come from a restored backup: only serve files inside the uploads folder.
        if not path or self.settings.uploads_dir.resolve() not in Path(path).resolve().parents or not Path(path).exists():
            raise NotFound("Photo not found")
        return path

    # ------------------------------------------------------------------ assessment
    def round_assessment(self, round_id):
        r = self._round_row(round_id)
        t = self.thresholds()
        fish = self.db.all("SELECT * FROM fish WHERE round_id = ?", (round_id,))
        pond = self.get_pond(r["pond_id"])
        mode = r.get("capture_mode") or "single"
        batch_fids = {f["id"] for f in fish} if mode == "batch" else {
            p["fish_id"] for p, _ in self._batch_photo_rows(round_id)
        }
        single_fish = [f for f in fish if f["id"] not in batch_fids]
        batch_only = (mode == "batch") or (mode == "auto" and len(fish) > 0 and len(single_fish) == 0)

        h = health.pond_status([f["status"] for f in single_fish], t)
        measured = fish if mode == "batch" else single_fish  # batch-counted fish are not a size sample
        weights = [w for w in (_first(f["scale_weight_g"], f["est_weight_g"]) for f in measured) if w is not None]
        ks = [f["k"] for f in measured if f["k"] is not None]
        mean_k = round(sum(ks) / len(ks), 3) if ks else None
        size = harvest.size_stats(weights, t)
        count = r["fish_count_n"] or pond.get("stocked_count")
        biomass = round(size["mean_weight_g"] * count / 1000, 2) if size["mean_weight_g"] and count else None
        points = [(p["doc"], p["avg"]) for p in self._history_points(r["pond_id"], exclude_round=round_id)]
        if size["mean_weight_g"] and r["days_of_culture"] is not None:
            points.append((r["days_of_culture"], size["mean_weight_g"]))
        growth = harvest.growth_trend(points, t)
        # Count-only rounds carry no health verdict, so readiness sees them as "no health data".
        ready = harvest.readiness(weights, mean_k, r["days_of_culture"], growth,
                                  health.INSUFFICIENT if batch_only else h["status"], t)
        classes = {c: sum(1 for f in single_fish if f["cls"] == c) for c in health.CLASSES}
        status_counts = {s: sum(1 for f in single_fish if f["status"] == s)
                         for s in HEALTH_LABELS + [health.UNSCREENED]}
        if batch_fids:
            status_counts[health.COUNTED] = len(batch_fids)
        model = self.active_weight_model()
        a = {
            "health": h, "readiness": ready, "growth": growth,
            "summary": {"n_fish": len(fish), "n_screened": sum(1 for f in single_fish if f["cls"]),
                        "single_fish_count": len(single_fish), "tilapia_count": len(batch_fids),
                        "n_measured": len(weights), "avg_weight_g": size["mean_weight_g"],
                        "biomass_kg": biomass, "count_used": count, "cv": size["cv"],
                        "share_at_target": size["share_at_target"], "mean_k": mean_k, "classes": classes,
                        "status_counts": status_counts},
            "thresholds": t.to_dict(),
            "thresholds_confirmed": bool(self.db.get_setting("thresholds_confirmed", False)),
            "weight_model": {"id": model.get("id"), "label": model.get("label"), "kind": model["kind"],
                             "provisional": model["kind"] == "power"},
            "screener": self.screener.info()["name"], "computed_at": time.time()}
        return health.count_only_assessment(a, capture_mode=mode) if batch_only else a

    def _history_points(self, pond_id, exclude_round=None):
        rows = self.db.all("SELECT id, days_of_culture, snapshot_json FROM rounds WHERE pond_id = ? AND "
                           "status = 'completed' ORDER BY days_of_culture", (pond_id,))
        pts = []
        for row in rows:
            if row["id"] == exclude_round or row["days_of_culture"] is None:
                continue
            avg = json.loads(row["snapshot_json"])["summary"]["avg_weight_g"]
            if avg:
                pts.append({"round_id": row["id"], "doc": row["days_of_culture"], "avg": avg})
        return pts

    def _round_brief(self, r):
        a = self._assessment_of(r, r["snapshot_json"]) if r.get("snapshot_json") else self.round_assessment(r["id"])
        return {"id": r["id"], "sampled_at": r["sampled_at"], "days_of_culture": r["days_of_culture"],
                "status": r["status"], "source": r["source"], "board_mode": bool(r["board_mode"]),
                "capture_mode": r.get("capture_mode") or "single",
                "health": a["health"]["status"], "readiness": a["readiness"]["status"],
                "avg_weight_g": a["summary"]["avg_weight_g"], "biomass_kg": a["summary"]["biomass_kg"],
                "n_fish": a["summary"]["n_fish"], "refer": a["summary"]["status_counts"].get(health.REFER, 0),
                # Count-only rounds carry no health verdict, not even a stored technician one (v1.1.0 rows).
                "tech_health": None if (r.get("capture_mode") == "batch" or a["health"]["status"] == health.COUNT_ONLY)
                else r["tech_health"],
                "tech_readiness": r["tech_readiness"]}

    def pond_overview(self, pond_id):
        pond = self.get_pond(pond_id)
        rounds = self.db.all("SELECT * FROM rounds WHERE pond_id = ? ORDER BY sampled_at DESC, id DESC", (pond_id,))
        briefs = [self._round_brief(r) for r in rounds]
        latest = next((r for r in rounds if r["status"] == "completed"), None)
        pts = self._history_points(pond_id)
        return {"pond": pond, "rounds": briefs,
                "latest": {**self._round_brief(latest), "assessment": self._assessment_of(latest, latest["snapshot_json"])}
                if latest else None,
                "growth": harvest.growth_trend([(p["doc"], p["avg"]) for p in pts], self.thresholds()),
                "points": pts}

    def list_rounds(self, pond_id=None, status=None, limit=50, offset=0):
        """Paginated list of sampling rounds across ponds, newest first."""
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        clauses = []
        params = []
        if pond_id is not None:
            clauses.append("r.pond_id = ?")
            params.append(int(pond_id))
        if status is not None:
            if status not in ("draft", "completed"):
                raise Invalid("Status must be draft or completed.")
            clauses.append("r.status = ?")
            params.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        total = self.db.one(f"SELECT COUNT(*) n FROM rounds r{where}", tuple(params))["n"]
        rows = self.db.all(
            "SELECT r.id, r.pond_id, p.name AS pond_name, r.sampled_at, r.days_of_culture, r.status, "
            "r.capture_mode, r.source, r.snapshot_json, r.completed_at, r.created_at "
            f"FROM rounds r JOIN ponds p ON p.id = r.pond_id{where} "
            "ORDER BY r.sampled_at DESC, r.id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
        items = []
        for r in rows:
            rid = r["id"]
            n_batches = len(self._batches(rid))
            if r["status"] == "completed" and r.get("snapshot_json"):
                snap = self._assessment_of(r, r["snapshot_json"])
                n_fish = snap["summary"]["n_fish"]
                health_lbl = snap["health"]["status"]
                readiness_lbl = snap["readiness"]["status"]
            else:
                n_fish = self.db.one("SELECT COUNT(*) n FROM fish WHERE round_id = ?", (rid,))["n"]
                health_lbl = "In progress"
                readiness_lbl = "In progress"
            items.append({
                "id": rid,
                "pond_id": r["pond_id"],
                "pond_name": r["pond_name"],
                "sampled_at": r["sampled_at"],
                "days_of_culture": r["days_of_culture"],
                "status": r["status"],
                "capture_mode": r["capture_mode"],
                "source": r["source"],
                "n_fish": n_fish,
                "n_batches": n_batches,
                "health": health_lbl,
                "readiness": readiness_lbl,
                "updated_at": r["completed_at"] or r["created_at"],
            })
        return {"items": items, "total": total}

    def dashboard(self):
        out = []
        for p in self.list_ponds():
            rounds = self.db.all("SELECT * FROM rounds WHERE pond_id = ? ORDER BY sampled_at DESC, id DESC", (p["id"],))
            latest = next((r for r in rounds if r["status"] == "completed"), None)
            out.append({"pond": p, "latest": self._round_brief(latest) if latest else None,
                        "drafts": [r["id"] for r in rounds if r["status"] == "draft"],
                        "n_rounds": len(rounds)})
        draft_page = self.list_rounds(status="draft", limit=1, offset=0)
        recent_page = self.list_rounds(limit=5, offset=0)
        return {
            "ponds": out,
            "current_round": draft_page["items"][0] if draft_page["items"] else None,
            "recent_rounds": recent_page["items"],
            "screener": self.screener.info(),
            "segmenter": self.segmenter_info(),
            "weight_model": self.weight_model_info()["active"],
            "thresholds_confirmed": bool(self.db.get_setting("thresholds_confirmed", False)),
        }

    # ------------------------------------------------------------------ verified label
    def review_fish(self, fish_id, signs, note, user):
        self.get_fish(fish_id)
        if signs not in TECH_SIGNS:
            raise Invalid("Signs must be none, erosion, red_sores or other.")
        self.db.update("fish", fish_id, {"tech_signs": signs, "tech_note": note, "reviewed_by": user,
                                         "reviewed_at": time.time()})
        return self.get_fish(fish_id)

    # ------------------------------------------------------------------ weight model
    def active_weight_model(self):
        row = self.db.one("SELECT * FROM weight_models WHERE active = 1 ORDER BY id DESC LIMIT 1")
        if not row:
            return weight.provisional_model(self.thresholds())
        m = json.loads(row["model_json"])
        m["id"] = row["id"]
        if row["includes_demo"]:
            m["label"] = m["label"] + " (fitted on demo data)"
        return m

    def _fit_rows(self, include_demo):
        sql = ("SELECT f.length_cm L, f.area_cm2 A, f.scale_weight_g W, r.pond_id grp, r.id rid FROM fish f "
               "JOIN rounds r ON r.id = f.round_id WHERE f.length_cm IS NOT NULL AND f.area_cm2 IS NOT NULL "
               "AND f.scale_weight_g IS NOT NULL" + ("" if include_demo else " AND f.source = 'real'"))
        rows = self.db.all(sql)
        by_pond = len({r["grp"] for r in rows}) >= 2
        return [{"L": r["L"], "A": r["A"], "W": r["W"], "group": r["grp"] if by_pond else r["rid"]} for r in rows], \
            "leave one pond out" if by_pond else "leave one round out"

    def weight_model_info(self):
        row = self.db.one("SELECT * FROM weight_models WHERE fit_json IS NOT NULL ORDER BY id DESC LIMIT 1")
        real_rows, _ = self._fit_rows(False)
        all_rows, _ = self._fit_rows(True)
        active = self.active_weight_model()
        return {"active": {"id": active.get("id"), "label": active["label"], "kind": active["kind"],
                           "provisional": active["kind"] == "power",
                           "terms": active.get("terms"), "range_L": active.get("range_L")},
                "last_fit": json.loads(row["fit_json"]) if row else None,
                "last_fit_at": row["created_at"] if row else None,
                "available_rows": {"real": len(real_rows), "including_demo": len(all_rows)},
                "min_rows": self.thresholds().weight_fit_min_fish}

    def fit_weight_model(self, user, include_demo=False):
        rows, scheme = self._fit_rows(include_demo)
        try:
            fit = weight.fit_models(rows, self.thresholds())
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
        fit["cv_scheme"] = scheme
        chosen = fit[fit["selected"]]
        self.db.run("UPDATE weight_models SET active = 0")
        self.db.insert("weight_models", {"created_by": user, "kind": "ols", "model_json": json.dumps(chosen),
                                         "fit_json": json.dumps(fit), "includes_demo": int(include_demo),
                                         "active": 1})
        self.refresh_drafts()
        return self.weight_model_info()

    def reset_weight_model(self):
        self.db.run("UPDATE weight_models SET active = 0")
        self.refresh_drafts()
        return self.weight_model_info()

    # ------------------------------------------------------------------ evaluation
    def batch_counting_eval(self, include_demo=True):
        """Compare system group-photo fish counts against operator hand counts."""
        src = "" if include_demo else " AND r.source = 'real'"
        check_rows = self.db.all(
            "SELECT bc.round_id, bc.batch_id, bc.system_count, bc.hand_count, bc.note, bc.updated_at, "
            "p.name AS pond, r.sampled_at "
            "FROM batch_checks bc JOIN rounds r ON r.id = bc.round_id JOIN ponds p ON p.id = r.pond_id "
            "WHERE bc.hand_count IS NOT NULL" + src + " ORDER BY bc.updated_at DESC, bc.round_id DESC"
        )
        if not check_rows:
            return {"n_batches": 0, "mae": None, "rmse": None, "exact_match_rate": None,
                    "mean_bias": None, "rows": []}
        # Look up batch display number `n` per (round_id, batch_id)
        batch_n = {}
        for rid in {r["round_id"] for r in check_rows}:
            for _, b in self._batch_photo_rows(rid):
                batch_n[(rid, str(b["id"]))] = b.get("n")
        rows = []
        diffs = []
        for r in check_rows:
            sys_c = int(r["system_count"])
            hand_c = int(r["hand_count"])
            diff = sys_c - hand_c
            diffs.append(diff)
            rows.append({
                "round_id": r["round_id"],
                "pond": r["pond"],
                "sampled_at": r["sampled_at"],
                "batch_id": r["batch_id"],
                "n": batch_n.get((r["round_id"], str(r["batch_id"]))),
                "system_count": sys_c,
                "hand_count": hand_c,
                "diff": diff,
                "note": r["note"],
            })
        n = len(diffs)
        return {
            "n_batches": n,
            "mae": round(sum(abs(d) for d in diffs) / n, 3),
            "rmse": round(math.sqrt(sum(d * d for d in diffs) / n), 3),
            "exact_match_rate": round(sum(1 for d in diffs if d == 0) / n, 4),
            "mean_bias": round(sum(diffs) / n, 3),
            "rows": rows,
        }

    def evaluation(self, include_demo=True):
        src = "" if include_demo else " AND r.source = 'real'"
        rounds = self.db.all("SELECT r.* FROM rounds r WHERE r.status = 'completed'" + src)
        hp, rp = [], []
        for r in rounds:
            snap = self._assessment_of(r, r["snapshot_json"])
            if r["tech_health"] and r.get("capture_mode") != "batch" and snap["health"]["status"] != health.COUNT_ONLY:
                hp.append((snap["health"]["status"], r["tech_health"]))
            if r["tech_readiness"]:
                sys_r = snap["readiness"]["status"]
                rp.append((harvest.APPROACHING if sys_r == harvest.SIZE_REVIEW else sys_r, r["tech_readiness"]))
        fsrc = "" if include_demo else " AND f.source = 'real'"
        fish = self.db.all("SELECT f.*, r.capture_mode FROM fish f JOIN rounds r ON r.id = f.round_id WHERE 1 = 1"
                           + fsrc)
        # Batch-origin fish (in batch or auto rounds) are counted, never screened: exclude from screening agreement.
        batch_fids = {
            p["fish_id"]
            for p in self.db.all("SELECT fish_id, result_json FROM photos WHERE current = 1")
            if json.loads(p.get("result_json") or "{}").get("batch")
        }
        screened_fish = [f for f in fish if f.get("capture_mode") != "batch" and f["id"] not in batch_fids]
        tech_map = {"none": health.HEALTHY, "erosion": health.EROSION, "red_sores": health.RED_SORES,
                    "other": "Other defect"}
        screen_labels = list(health.CLASSES)
        screen_pairs = [(f["cls"] or "Not screened", tech_map[f["tech_signs"]]) for f in screened_fish
                        if f["tech_signs"]]
        refer_pairs = [(f["status"], health.REFER if f["tech_signs"] in ("erosion", "red_sores") else "no")
                       for f in screened_fish if f["tech_signs"]]
        sm = ev.agreement(screen_pairs, screen_labels)
        per_round = {}
        for f in fish:
            if f["est_weight_g"] is not None and f["scale_weight_g"] is not None:
                per_round.setdefault(f["round_id"], []).append((f["est_weight_g"], f["scale_weight_g"]))
        avg_pairs = [(sum(a for a, _ in v) / len(v), sum(b for _, b in v) / len(v)) for v in per_round.values()]
        n_demo = sum(1 for r in rounds if r["source"] == "demo")
        bench = self.benchmarks()
        return {
            "health": {**ev.agreement(hp, HEALTH_LABELS), "refer_recall": ev.refer_recall(hp)},
            "readiness": ev.agreement(rp, READY_LABELS),
            "screening": {**sm, "n_reviewed": len(screen_pairs),
                          "other_or_unscreened": sum(1 for s, t in screen_pairs
                                                     if s not in screen_labels or t not in screen_labels),
                          "fish_refer_recall": ev.refer_recall(refer_pairs)},
            "batch_counting": self.batch_counting_eval(include_demo),
            "length_error": ev.error_stats([(f["length_cm"], f["ruler_length_cm"]) for f in fish]),
            "weight_error": ev.error_stats([(f["est_weight_g"], f["scale_weight_g"]) for f in fish]),
            "avg_weight_error": ev.error_stats(avg_pairs),
            "retakes": self.retake_stats(include_demo),
            "weight_model": self.weight_model_info(),
            "rounds_used": len(rounds), "demo_rounds": n_demo,
            "benchmarks": bench,
            "deployed_models": bench.get("deployed_models", []),
        }

    def retake_stats(self, include_demo=True):
        """Count distinct uploaded raw photos and how many had image-quality issues (or legacy p.ok = 0)."""
        rows = self.db.all(
            "SELECT p.path, p.ok, p.result_json FROM photos p JOIN fish f ON f.id = p.fish_id"
            + ("" if include_demo else " WHERE f.source = 'real'")
        )
        by_path = {}
        for r in rows:
            key = r["path"] or f"id:{id(r)}"
            flagged = (r["ok"] == 0)
            if not flagged and r.get("result_json"):
                try:
                    q = json.loads(r["result_json"]).get("quality")
                    if isinstance(q, dict) and q.get("ok") is False:
                        flagged = True
                except (TypeError, ValueError):
                    pass
            by_path[key] = by_path.get(key, False) or flagged
        total = len(by_path)
        failed = sum(1 for v in by_path.values() if v)
        return {"total": total, "failed": failed, "rate": round(failed / total, 4) if total else None}

    def benchmarks(self):
        from .benchmarks import load_benchmarks

        return load_benchmarks(self.settings.benchmarks_dir, self.screener.info(), self.segmenter_info())

    # ------------------------------------------------------------------ export / backup
    def export_csv(self, kind, round_id=None):
        buf = io.StringIO()
        if kind == "fish":
            sql = (
                "SELECT p.name pond, r.id round_id, r.sampled_at, r.days_of_culture, r.capture_mode, f.code, "
                "f.source, f.cls, f.conf, f.status, f.length_cm, f.area_cm2, f.est_weight_g, f.k, f.scale_weight_g, "
                "f.ruler_length_cm, f.tech_signs, f.tech_note, f.sides, f.id _fid "
                "FROM fish f JOIN rounds r ON r.id = f.round_id JOIN ponds p ON p.id = r.pond_id"
            )
            params = ()
            if round_id is not None:
                if isinstance(round_id, bool) or not isinstance(round_id, int) or round_id <= 0:
                    raise Invalid("round_id must be a positive integer.")
                sql += " WHERE r.id = ?"
                params = (round_id,)
            sql += " ORDER BY r.sampled_at, f.id"
            raw_rows = self.db.all(sql, params)
            # Enrich with batch metadata & batch_checks
            checks = {
                (c["round_id"], str(c["batch_id"])): c
                for c in self.db.all("SELECT round_id, batch_id, system_count, hand_count FROM batch_checks")
            }
            batch_by_fish = {}
            if raw_rows:
                fids = [r["_fid"] for r in raw_rows]
                marks = ",".join("?" for _ in fids)
                for p in self.db.all(f"SELECT fish_id, result_json FROM photos WHERE current = 1 AND fish_id IN ({marks})",
                                     tuple(fids)):
                    b = json.loads(p.get("result_json") or "{}").get("batch")
                    if b:
                        batch_by_fish[p["fish_id"]] = b
            rows = []
            for r in raw_rows:
                fid = r.pop("_fid")
                b = batch_by_fish.get(fid)
                bid = str(b["id"]) if b and b.get("id") is not None else None
                chk = checks.get((r["round_id"], bid)) if bid else None
                row = self._csv_fish_row(r, b)
                row["batch_id"] = bid
                row["seg_conf"] = b.get("seg_conf") if b else None
                row["batch_system_count"] = chk["system_count"] if chk else (b.get("fish_count") if b else None)
                row["batch_hand_count"] = chk["hand_count"] if chk else None
                rows.append({k: _csv_safe(v) for k, v in row.items()})
        elif kind == "rounds":
            rows = []
            for r in self.db.all("SELECT r.*, p.name pond FROM rounds r JOIN ponds p ON p.id = r.pond_id "
                                 "ORDER BY r.sampled_at"):
                b = self._round_brief(r)
                batches = self._batches(r["id"])
                sys_tot = sum(x["system_count"] for x in batches if x.get("system_count") is not None) if batches else None
                hand_vals = [x["hand_count"] for x in batches if x.get("hand_count") is not None]
                hand_tot = sum(hand_vals) if hand_vals else None
                row = {
                    "pond": r["pond"],
                    **{k: v for k, v in b.items()},
                    "capture_mode": r["capture_mode"],
                    "n_batches": len(batches),
                    "batch_system_total": sys_tot,
                    "batch_hand_total": hand_tot,
                }
                rows.append({k: _csv_safe(v) for k, v in row.items()})
        else:
            raise NotFound("Unknown export")
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        return buf.getvalue()

    @staticmethod
    def _csv_fish_row(row, batch=None):
        """One fish CSV row. Batch-origin fish read as Tilapia / Counted with the segmenter's confidence."""
        row = dict(row)
        rj = row.pop("_result_json", None)
        row["capture_mode"] = row.get("capture_mode") or "single"
        b = batch if batch is not None else ((json.loads(rj or "{}") or {}).get("batch") if rj else None)
        if row["capture_mode"] == "batch" or b:
            b = b or {}
            # Counted, never screened: no technician lesion review either (stored values kept in the database).
            row.update({"cls": pipeline.BATCH_CLASS, "conf": b.get("seg_conf"), "status": health.COUNTED,
                        "tech_signs": None, "tech_note": None})
        return row

    def backup_zip(self):
        out = io.BytesIO()
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "tilapiers.db"
            # Photos are only deleted under the round lock, so holding it keeps every photo the snapshot refers to.
            with self._round_lock:
                dst = sqlite3.connect(snap)
                with self.db._lock:
                    self.db.conn.backup(dst)
                dst.close()
                with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                    z.write(snap, "tilapiers.db")
                    for f in self.settings.uploads_dir.rglob("*"):
                        if f.is_file():
                            z.write(f, "uploads/" + f.relative_to(self.settings.uploads_dir).as_posix())
        return out.getvalue()

    def _session_epochs(self, conn):
        out = {}
        for key, value in conn.execute("SELECT key, value_json FROM settings WHERE key LIKE 'session_epoch:%'"):
            try:
                v = json.loads(value)
            except (TypeError, ValueError):
                continue
            if isinstance(v, int) and not isinstance(v, bool):
                out[key] = v
        return out

    def restore_zip(self, data):
        """Replace all records and photos with a backup.

        Everything is staged and checked first (inside the data folder, so the final moves are renames on one
        disk); live data is touched only once the whole backup has been read without error, and the previous
        photos folder is kept until the database copy has succeeded. Every account must log in again afterwards:
        the session epochs are moved past both the live and the restored values, so no earlier cookie works.
        """
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise Invalid("That file is not a Tilapiers backup (.zip).") from exc
        infos = z.infolist()
        if "tilapiers.db" not in z.namelist():
            raise Invalid("The backup does not contain tilapiers.db.")
        if sum(i.file_size for i in infos) > MAX_RESTORE_EXPANDED_BYTES:
            raise Invalid("The backup is too large to restore.")
        data_dir = self.settings.data_dir
        uploads = self.settings.uploads_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=data_dir))
        old_uploads = None
        committed = False
        try:
            # 1. stage and check the database (migrated to the current schema and labels here, not live)
            try:
                z.extract("tilapiers.db", staging)
            except (zipfile.BadZipFile, zlib.error, OSError, EOFError) as exc:
                raise Invalid("The backup database could not be read.") from exc
            staged_db = staging / "tilapiers.db"
            src = sqlite3.connect(staged_db)
            try:
                if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise Invalid("The backup database is damaged.")
                if not src.execute("SELECT name FROM sqlite_master WHERE name = 'users'").fetchone():
                    raise Invalid("The backup database has no users table.")
                if not src.execute("SELECT 1 FROM users WHERE active = 1").fetchone():
                    raise Invalid("The backup has no active user.")
            except sqlite3.DatabaseError as exc:
                raise Invalid("The backup database is damaged.") from exc
            finally:
                src.close()
            try:
                Database(staged_db, snapshot_before_migrate=False).close()
            except sqlite3.DatabaseError as exc:
                raise Invalid("The backup database is damaged.") from exc

            # 2. stage every photo (zip-slip guard; a damaged entry aborts before anything live changes)
            new_uploads = staging / "uploads"
            new_uploads.mkdir()
            root = new_uploads.resolve()
            for info in infos:
                name = info.filename
                if not name.startswith("uploads/") or name.endswith("/"):
                    continue
                target = (new_uploads / name[len("uploads/"):]).resolve()
                if root not in target.parents:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with z.open(info) as fin, open(target, "wb") as fout:
                        shutil.copyfileobj(fin, fout)
                except (zipfile.BadZipFile, zlib.error, OSError, EOFError) as exc:
                    raise Invalid(f"The backup photo {name} could not be read.") from exc

            # 3. finish the staged copy: same schema as the live one, valid foreign keys, every photo present
            src = sqlite3.connect(staged_db)
            try:
                src.execute("PRAGMA foreign_keys = ON")
                self._check_restored_schema(src)
                if src.execute("PRAGMA foreign_key_check").fetchall():
                    raise Invalid("The backup database has broken references.")
                for pid, path, ann in src.execute("SELECT id, path, annotated_path FROM photos").fetchall():
                    vals = []
                    for col in (path, ann):
                        if not col:
                            vals.append(col)
                            continue
                        parts = Path(col.replace("\\", "/")).parts
                        # the last "uploads" folder in the path: the data folder itself may sit under one
                        cut = max((i for i, part in enumerate(parts[:-1]) if part == "uploads"), default=None)
                        rel = Path(*parts[cut + 1:]) if cut is not None else None
                        staged_file = (new_uploads / rel).resolve() if rel else None
                        if staged_file is None or root not in staged_file.parents or not staged_file.is_file():
                            raise Invalid("The backup is missing some of its photos.")
                        vals.append(str(uploads / rel))
                    src.execute("UPDATE photos SET path = ?, annotated_path = ? WHERE id = ?", (*vals, pid))
                src.commit()
            except sqlite3.DatabaseError as exc:
                raise Invalid("The backup database is damaged.") from exc
            finally:
                src.close()

            # 4. swap in, holding off logins, password changes and round edits until it is done
            with self._auth_lock, self._round_lock, self.db._lock:
                # no session issued before the restore stays valid (set on the staged copy, before it goes live)
                src = sqlite3.connect(staged_db)
                try:
                    floor = max([0, *self._session_epochs(self.db.conn).values(),
                                 *self._session_epochs(src).values()]) + 1
                    src.executemany("INSERT INTO settings (key, value_json) VALUES (?, ?) ON CONFLICT(key) "
                                    "DO UPDATE SET value_json = excluded.value_json",
                                    [(f"session_epoch:{uid}", json.dumps(floor))
                                     for (uid,) in src.execute("SELECT id FROM users").fetchall()])
                    src.commit()
                finally:
                    src.close()

                if uploads.exists():
                    old_uploads = data_dir / f".uploads-before-restore-{int(time.time() * 1000)}"
                    try:
                        uploads.rename(old_uploads)
                    except OSError as exc:  # e.g. Windows: a photo is open in another program
                        old_uploads = None
                        raise Invalid("A photo is in use by another program. Close it and try the restore "
                                      "again.") from exc
                try:
                    new_uploads.rename(uploads)
                    staged = Database(staged_db, snapshot_before_migrate=False)
                    try:
                        staged.conn.backup(self.db.conn)
                    finally:
                        staged.close()
                except Exception:
                    self._put_uploads_back(uploads, old_uploads, staging)
                    raise
                committed = True
                self._restore_gen += 1
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            # the previous photos are deleted only once the restore is in; after a failed put-back they stay
            if committed and old_uploads is not None:
                shutil.rmtree(old_uploads, ignore_errors=True)

    def _check_restored_schema(self, conn):
        """Every live table and column must exist in the restored database, or the copy would break the app."""
        for (table,) in self.db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                             "AND name NOT LIKE 'sqlite_%'").fetchall():
            # (column, primary-key position) and the foreign keys, so a table that lost its keys is refused too
            live = {(r[1], r[5]) for r in self.db.conn.execute(f'PRAGMA table_info("{table}")')}
            restored = {(r[1], r[5]) for r in conn.execute(f'PRAGMA table_info("{table}")')}
            live_fk = {(r[2], r[3], r[4], r[6]) for r in self.db.conn.execute(f'PRAGMA foreign_key_list("{table}")')}
            restored_fk = {(r[2], r[3], r[4], r[6]) for r in conn.execute(f'PRAGMA foreign_key_list("{table}")')}
            if not (live <= restored and live_fk <= restored_fk):
                raise Invalid("The backup database does not match this version of Tilapiers.")

    @staticmethod
    def _put_uploads_back(uploads, old_uploads, staging):
        """Undo the photos-folder swap. The previous folder is only ever renamed, never deleted, here."""
        if old_uploads is None:
            return
        try:
            if uploads.exists():
                uploads.rename(staging / "uploads-discarded")
            old_uploads.rename(uploads)
        except OSError:
            log.exception("Restore failed and the previous photos could not be put back; they are kept in %s",
                          old_uploads)

    # ------------------------------------------------------------------ content
    def list_content(self):
        return self.db.all("SELECT key, title, body_md, updated_at FROM content ORDER BY key")

    def get_content(self, key):
        c = self.db.one("SELECT key, title, body_md, updated_at FROM content WHERE key = ?", (key,))
        if not c:
            raise NotFound("Page not found")
        return c

    def set_content(self, key, title, body_md):
        self.db.run("INSERT INTO content (key, title, body_md, updated_at) VALUES (?, ?, ?, ?) ON CONFLICT(key) "
                    "DO UPDATE SET title = excluded.title, body_md = excluded.body_md, updated_at = excluded.updated_at",
                    (key, title, body_md, time.time()))
        return self.get_content(key)
