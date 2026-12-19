import csv
import io


def test_round_history_filters_and_paginates_newest_first(capture_client):
    client = capture_client
    first = client.post("/api/ponds", json={"name": "Pond North"}).json()["id"]
    second = client.post("/api/ponds", json={"name": "Pond South"}).json()["id"]
    ids = []
    for pond, date, mode in ((first, "2026-11-03", "single"), (second, "2026-11-02", "batch"),
                             (first, "2026-11-01", "auto"), (second, "2026-11-03", "auto")):
        round_ = client.post("/api/rounds", json={"pond_id": pond, "sampled_at": date, "capture_mode": mode})
        assert round_.status_code == 201
        ids.append(round_.json()["id"])
    assert client.post(f"/api/rounds/{ids[0]}/complete").status_code == 200
    assert client.post(f"/api/rounds/{ids[1]}/complete").status_code == 200

    response = client.get("/api/rounds", params={"limit": 2, "offset": 1})
    assert response.status_code == 200
    page = response.json()
    assert page["total"] == 4
    assert [(r["id"], r["status"], r["capture_mode"]) for r in page["items"]] == [
        (ids[0], "completed", "single"), (ids[1], "completed", "batch"),
    ]
    drafts = client.get("/api/rounds", params={"pond_id": first, "status": "draft"}).json()
    assert drafts["total"] == 1
    assert [(r["id"], r["pond_name"], r["status"]) for r in drafts["items"]] == [(ids[2], "Pond North", "draft")]
    done = client.get("/api/rounds", params={"status": "completed"}).json()
    assert done["total"] == 2
    assert [r["id"] for r in done["items"]] == ids[:2]

    response = client.get("/api/dashboard")
    assert response.status_code == 200
    dashboard = response.json()
    assert (dashboard["current_round"]["id"], dashboard["current_round"]["status"]) == (ids[3], "draft")
    assert [r["id"] for r in dashboard["recent_rounds"]] == [ids[3], *ids[:3]]
    assert dashboard["segmenter"]["available"] is True


def test_exports_append_group_counts_and_escape_formula_cells(capture_client, photo_upload):
    client = capture_client
    names = ["=North", "+South", "-East", "@West"]
    for name in names:
        pond = client.post("/api/ponds", json={"name": name})
        assert pond.status_code == 201
        round_ = client.post("/api/rounds", json={"pond_id": pond.json()["id"]})
        assert round_.status_code == 201
        path = f"/api/rounds/{round_.json()['id']}"
        group = client.post(f"{path}/capture", files=photo_upload)
        assert group.status_code == 200
        batch = group.json()["batch"]
        assert client.patch(f"{path}/batches/{batch['id']}", json={"hand_count": 3}).status_code == 200
        assert client.post(f"{path}/complete").status_code == 200

    headers = {
        "fish": ["capture_mode", "batch_id", "seg_conf", "batch_system_count", "batch_hand_count"],
        "rounds": ["capture_mode", "n_batches", "batch_system_total", "batch_hand_total"],
    }
    for kind, columns in headers.items():
        response = client.get(f"/api/export/{kind}.csv")
        assert response.status_code == 200
        reader = csv.DictReader(io.StringIO(response.text))
        assert reader.fieldnames[-len(columns):] == columns
        rows = list(reader)
        assert {r["pond"] for r in rows} == {"'" + name for name in names}
        assert {r["capture_mode"] for r in rows} == {"auto"}
        if kind == "fish":
            assert len(rows) == 8 and all(r["batch_id"] for r in rows)
            assert {(r["seg_conf"], r["batch_system_count"], r["batch_hand_count"]) for r in rows} == {
                ("0.95", "2", "3"), ("0.82", "2", "3"),
            }
        else:
            assert len(rows) == 4
            assert {(r["n_batches"], r["batch_system_total"], r["batch_hand_total"]) for r in rows} == {("1", "2", "3")}
