"""First-start data: an operator account, FAQ and About Us pages, and (demo mode only)
two example ponds with several completed sampling rounds. Everything the demo
creates is stored with source='demo' and labeled "Demo data" in the UI."""

import hashlib
import json
import math
import os
import random
from datetime import date, timedelta

from .rules import health

FAQS = """## How automatic scanning works
- Start a scan and take or choose a photo. You do not need to pick single fish or batch first.
- **1 fish**: Tilapiers checks the fish for visible skin defects (skin erosion, red sores). You can add **Side B (the other side)** so both sides are checked together.
- **2 or more fish**: Tilapiers outlines and numbers every tilapia (#1, #2, …) and counts them. You can record an optional **Hand count** to compare. Batch photos are counted only, not checked for skin defects.
- **No fish found**: the photo is kept as one fish marked **Not screened**, with tips for a better photo. Retake it, or remove the fish.
- If a photo went the wrong way, tap **Multiple fish? Count as batch** or **Only 1 fish? Check health** under the result. The same photo is used again.

## Setting up the sampling station
1. Fix the phone on a stand, or hold it steady, so it points straight down at the fish.
2. Lay each sampled fish (or group of fish) on a plain, matte surface in good, even light.
3. Keep the facility scale and a ruler next to the station for manual weight and length entries.

## Taking clear photographs
- For single-fish health checks, photograph **both sides** (Side A and Side B) and fill most of the frame with the fish, **including the tail fin**.
- For group photos, spread the fish out side by side on a plain surface so outlines stay clear and separate.
- Avoid deep shade, direct glare and motion blur. If a photo has a quality issue, Tilapiers notes it under the result and tracks it in the image-quality retake rate so you can retake while the fish is still out.
- Weight, length and the condition factor K come from the manual scale weight and ruler length you enter.

## Comparing group counts with a hand count
- Every group photo has an inline **Hand count** field (editable during the draft round or after the round is completed).
- Tilapiers shows the live difference (System: N · Hand: M · Diff: ±k) and aggregates MAE, RMSE, exact-match rate, and mean bias under **Results & accuracy**.

## Reading the Health status
- **Normal**: no visible defect was flagged and the condition factor is in range.
- **Watch**: a possible defect below the referral cutoff, or a condition factor outside the range.
- **Needs action**: a visible skin defect flagged at or above the referral cutoff. Set the fish apart and check it closely.
- Screening is **not a diagnosis** and does not name a disease. A confirmed diagnosis needs laboratory tests.

## What the defect flags mean
- **Skin erosion**: worn or eroded skin, missing scales or pale patches.
- **Red sores**: red, bleeding sores, ulcers or reddened fins.
- **Healthy**: no visible defect was flagged on the photographed sides.

## Reading the Harvest readiness status
- The status combines five indicators: the share of fish at the target size, weight uniformity (CV), growth, condition factor K, and days of culture.
- **Ready** is shown only when all five are met **and** the pond Health status is Normal. Otherwise the status reads *"Size reached - health review needed"*.
- The status describes the pond at the sampling round. It is not a harvest-date forecast, and the harvest decision stays with the caretaker.

## What do "provisional" and "demo data" mean?
- **Provisional cutoff**: the value has not been confirmed with BFAR yet.
- **Demo data**: example records created for presentations. They are never mixed into real results unless you choose to.
"""

ABOUT = """**TILAPIERS: A Hybrid YOLOv11 Web-Based Framework for Health Monitoring and Batch Identification of Nile Tilapia**

Tilapiers is a web-based hybrid framework combining YOLO instance segmentation and defect detection, regression models, and rule-based aquaculture logic. It supports health monitoring, batch fish counting, weight tracking, and harvest readiness assessment in outdoor Nile tilapia (*Oreochromis niloticus*) ponds.

It turns the caretaker's routine inspection into a standardized, recorded process using only a smartphone browser and the facility's scale and ruler. No pond sensors or printed calibration boards are required.

### Modules
- **Smart Auto-Detect Capture**: automatically detects whether a photo shows one fish (screening both Side A and Side B) or a group of fish (outlining, numbering, and counting each tilapia).
- **Batch Identification & Fish Counting**: uses YOLO11s-seg instance segmentation with overlap deduplication and hand-count verification to identify and count multiple tilapia in one photo.
- **Fish Health Monitoring**: uses YOLOv8s defect screening to flag visible skin defects (skin erosion, red sores) and assigns Normal, Watch, or Needs action to each fish and pond.
- **Weight Tracking & Harvest Readiness**: records scale weight and ruler length, computes condition factor K, biomass, growth trends, and evaluates five readiness criteria with health clearance.

### Study & Researchers
John Lawrence S. Castillo · Nick Jamesly M. Figuracion · Ferdinand T. Masi Jr. · Julian J. Urbano
College of Computer Studies, Technological Institute of the Philippines, Quezon City
**CS 401 – Thesis 2** · Section **CS42S1** · Adviser: **Ms. Monaliza C. Gregorio** · Instructor: **Ms. Janice A. Capule** · in cooperation with BFAR

*Tilapiers supports, and does not replace, the decisions of the caretaker.*
"""

# SHA-256 of the FAQ/About copy seeded by earlier versions. A stored page that matches an unedited legacy
# hash is automatically upgraded to the current copy; any page edited by the operator keeps its text.
LEGACY_SEED_SHA256 = {
    "457d13d65e415b5036c15a88b27d9dcff403a00108888c3021db1be389ce9ce5",  # FAQs as seeded by e0ed8d8
    "b7178177894b46995292d55b7ff3a54b656fb81c6a735bb04ebdd6e0a6692fc1",  # FAQs, single-operator interim copy
    "6416e55f36532aae3aa18e47d53146c10f33dd3966172ca9add666a8688e0988",  # About as seeded by e0ed8d8
    "a07aec8b035b50d081259382ae15e86f90ca69549d9d7aa96b4e4a758515352c",  # FAQs as seeded by 64fa77c
    "e4811e33538b4aa01943e3168f31988b647585ebb18ea022b1e9901f6dd9a3c0",  # About as seeded by 64fa77c
    "9a426f22a8c41bdc74b70031562afab807041936b7fb0a1a74b1df9d903ece43",  # FAQs as seeded by 3cf0ced
    "f5e0883ed2a6da49f3ef6ccf87e5917ae086bdb7f4b7c657dd39cd37fb1c0aa4",  # About as seeded by 3cf0ced
    "2ce7485446f28a8cd4b4daa73ef58c3e17f4401a00cf1ac611326da1f8fd172e",  # FAQs as seeded by 3564464
}


def _is_legacy_seed(body):
    raw = body or ""
    if hashlib.sha256(raw.encode("utf-8")).hexdigest() in LEGACY_SEED_SHA256:
        return True
    # Older label migrations (db.migrate_legacy) swap "Refer to technician" -> "Needs action" before seed runs.
    original = raw.replace(health.REFER, health.LEGACY_REFER)
    return hashlib.sha256(original.encode("utf-8")).hexdigest() in LEGACY_SEED_SHA256


LEGACY_DEMO_USERNAMES = ("caretaker", "technician", "admin")


def seed_base(svc, demo=False):
    # A database that already has accounts keeps them (and their passwords): an upgraded install never gains a
    # second account with a default password. Demo mode always has the documented operator account.
    has_operator = svc.db.one("SELECT id FROM users WHERE username = ?", ("operator",))
    if not has_operator and (demo or not svc.db.one("SELECT id FROM users LIMIT 1")):
        if demo:
            pw = "operator123"
        else:
            pw = (
                os.environ.get("TILAPIERS_OPERATOR_PASSWORD")
                or os.environ.get("TILAPIERS_ADMIN_PASSWORD")
                or "operator123"
            )
        svc.create_user({"username": "operator", "password": pw, "full_name": "Operator"})
    if demo:
        for legacy in LEGACY_DEMO_USERNAMES:
            row = svc.db.one("SELECT id FROM users WHERE username = ? AND active = 1", (legacy,))
            if row:
                svc.db.run("UPDATE users SET active = 0 WHERE id = ?", (row["id"],))
                svc.bump_session_epoch(row["id"])
    for key, title, body in (("faqs", "Frequently asked questions", FAQS), ("about", "About Tilapiers", ABOUT)):
        row = svc.db.one("SELECT body_md FROM content WHERE key = ?", (key,))
        if not row or _is_legacy_seed(row["body_md"]):
            svc.set_content(key, title, body)
    if demo and not svc.db.one("SELECT id FROM ponds LIMIT 1"):
        seed_demo(svc)


# (name, stocked count, days of culture per round, logistic growth: max g, rate, midpoint, CV, capture)
DEMO_PONDS = [
    ("Pond 1 - Earthen (demo)", 1500, [30, 60, 90, 120, 150], (450, 0.035, 110), 0.15),
    ("Pond 2 - Earthen (demo)", 1200, [30, 60, 90, 110], (480, 0.040, 90), 0.17),
]
CONDITIONS = ["open sunlight", "shade", "overcast"]
FISH_PER_ROUND = 20


def _mean_weight(day, params):
    top, rate, mid = params
    return top / (1 + math.exp(-rate * (day - mid)))


def seed_demo(svc):
    rng = random.Random(26)
    stocked = date.today() - timedelta(days=160)
    plan = []
    for p_i, (name, count, days, growth, cv) in enumerate(DEMO_PONDS):
        pond = svc.create_pond({"name": name, "location": "BFAR demo site", "setup": "Earthen pond",
                                "stocked_at": stocked.isoformat(), "stocked_count": count}, source="demo")
        for r_i, doc in enumerate(days):
            rnd = svc.create_round(pond["id"], {"sampled_at": (stocked + timedelta(days=doc)).isoformat(),
                                                "days_of_culture": doc,
                                                "capture_condition": CONDITIONS[(r_i + p_i) % 3]},
                                   "operator", source="demo")
            mean = _mean_weight(doc, growth)
            latest = r_i == len(days) - 1
            for k in range(FISH_PER_ROUND):
                w = max(5.0, rng.gauss(mean, cv * mean))
                ruler = (w / 0.0145) ** (1 / 3) * rng.uniform(0.985, 1.015)
                cls, conf = health.HEALTHY, round(rng.uniform(0.82, 0.97), 3)
                if p_i == 1 and latest and k in (3, 11):
                    cls, conf = health.RED_SORES, (0.62, 0.71)[k == 11]
                fish = svc.add_fish(rnd["id"], {"scale_weight_g": round(w, 1), "ruler_length_cm": round(ruler, 1)},
                                    source="demo")
                svc.db.update("fish", fish["id"], {"cls": cls, "conf": conf, "sides": 2})
            plan.append((rnd["id"], p_i, r_i, latest))

    t, model = svc.thresholds(), svc.active_weight_model()
    for rid, p_i, r_i, latest in plan:
        for f in svc.db.all("SELECT id FROM fish WHERE round_id = ?", (rid,)):
            svc._derive(f["id"], t, model)
        done = svc.complete_round(rid)
        a = done["assessment"]
        # The operator's independent checks for the earlier rounds (the latest ones wait in the queue)
        if not latest:
            tech_h = a["health"]["status"]
            tech_r = a["readiness"]["status"]
            if tech_r not in ("Not Ready", "Approaching", "Ready"):
                tech_r = "Approaching"
            if (p_i, r_i) == (0, 2):
                tech_r = "Approaching"  # one disagreement, as in real life
            svc.set_round_assessment(rid, tech_h if tech_h in (health.NORMAL, health.WATCH, health.REFER) else None,
                                     tech_r, "operator")
            for f in svc.db.all("SELECT id, cls FROM fish WHERE round_id = ? LIMIT 6", (rid,)):
                svc.review_fish(f["id"], "none" if f["cls"] == health.HEALTHY else "red_sores", None, "operator")
        elif p_i == 0:
            svc.set_round_assessment(rid, health.NORMAL, "Ready", "operator")
    svc.db.set_setting("demo_seeded", json.dumps(True))
