"""The /api/memory blueprint: list, add, edit, archive and restore facts."""

from __future__ import annotations

import pytest


@pytest.fixture
def client(app):
    return app.test_client()


def _add(client, topic="cloud", fact="No AWS experience."):
    r = client.post("/api/memory", json={"topic": topic, "fact": fact})
    assert r.status_code == 201
    return r.get_json()["fact"]


def test_list_empty(client):
    body = client.get("/api/memory").get_json()
    assert body["ok"] and body["facts"] == []
    assert body["topics"][0] == "eligibility" and "letter-prefs" in body["topics"]


def test_create_then_list(client):
    f = _add(client)
    assert f["source"] == "manual" and f["topic"] == "cloud"
    assert [x["id"] for x in client.get("/api/memory").get_json()["facts"]] == [f["id"]]


def test_create_bad_topic_400(client):
    r = client.post("/api/memory", json={"topic": "zzz", "fact": "x"})
    assert r.status_code == 400 and r.get_json()["ok"] is False
    r = client.post("/api/memory", data="nope")
    assert r.status_code == 400


def test_patch_updates_and_sets_manual_source(client, cfg):
    from jobarr import memory, runs

    conn = runs.connect(cfg.runs.runs_db)
    fid = memory.add_fact(conn, "cloud", "No AWS.", "seed")
    conn.close()
    r = client.patch(f"/api/memory/{fid}", json={"fact": "Used AWS S3 once.", "topic": "cloud"})
    assert r.status_code == 200
    f = r.get_json()["fact"]
    assert f["fact"] == "Used AWS S3 once." and f["source"] == "manual"


def test_patch_empty_fact_400(client):
    f = _add(client)
    r = client.patch(f"/api/memory/{f['id']}", json={"fact": "   "})
    assert r.status_code == 400
    assert client.get("/api/memory").get_json()["facts"][0]["fact"] == "No AWS experience."


def test_patch_missing_404(client):
    assert client.patch("/api/memory/999", json={"fact": "x"}).status_code == 404


def test_delete_archives_and_restore(client):
    f = _add(client)
    assert client.delete(f"/api/memory/{f['id']}").get_json() == {"ok": True}
    assert client.get("/api/memory").get_json()["facts"] == []
    archived = client.get("/api/memory?archived=1").get_json()["facts"]
    assert [x["archived"] for x in archived] == [1]
    assert client.patch(f"/api/memory/{f['id']}", json={"fact": "x"}).status_code == 404
    r = client.post(f"/api/memory/{f['id']}/restore")
    assert r.status_code == 200 and r.get_json()["fact"]["archived"] == 0
    assert client.delete("/api/memory/999").status_code == 404
    assert client.post("/api/memory/999/restore").status_code == 404


def test_requires_login(authed_app):
    assert authed_app.test_client().get("/api/memory").status_code == 401


def test_patch_text_keeps_the_old_wording_archived(client):
    f = _add(client)
    r = client.patch(f"/api/memory/{f['id']}", json={"fact": "Used AWS S3 once.", "topic": "cloud"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["fact"]["fact"] == "Used AWS S3 once." and body["fact"]["id"] != f["id"]
    assert body["replaced_id"] == f["id"]
    assert [x["id"] for x in client.get("/api/memory").get_json()["facts"]] == [body["fact"]["id"]]
    archived = [x for x in client.get("/api/memory?archived=1").get_json()["facts"] if x["archived"]]
    assert [(x["id"], x["fact"]) for x in archived] == [(f["id"], "No AWS experience.")]


def test_patch_topic_only_keeps_id_and_source(client, cfg):
    from jobarr import memory, runs

    conn = runs.connect(cfg.runs.runs_db)
    fid = memory.add_fact(conn, "cloud", "No AWS.", "seed")
    conn.close()
    r = client.patch(f"/api/memory/{fid}", json={"fact": "No AWS.", "topic": "it"})
    body = r.get_json()
    assert r.status_code == 200 and body["replaced_id"] is None
    assert (body["fact"]["id"], body["fact"]["topic"], body["fact"]["source"]) == (fid, "it", "seed")


def test_patch_duplicate_text_400(client):
    _add(client)
    other = _add(client, fact="No Azure experience.")
    r = client.patch(f"/api/memory/{other['id']}", json={"fact": "No AWS experience."})
    assert r.status_code == 400 and "already says this" in r.get_json()["error"]


def test_tidy_status_request_and_undo(client, cfg):
    from jobarr import memory, memory_tidy, runs
    s = client.get("/api/memory/tidy").get_json()
    assert s["ok"] and s["pending"] is False and s["last"] is None
    assert client.post("/api/memory/tidy").status_code == 400  # fewer than two facts
    conn = runs.connect(cfg.runs.runs_db)
    a = memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    b = memory.add_fact(conn, "cloud", "Has never used AWS.", "seed")
    r = client.post("/api/memory/tidy")
    assert r.status_code == 202 and r.get_json()["pending"] is True
    plan = memory_tidy.validate({"merge": [{"ids": [a, b], "fact": "No AWS."}]},
                                memory.list_facts(conn))
    row = memory_tidy.apply(conn, plan)
    conn.close()
    s = client.get("/api/memory/tidy").get_json()
    assert s["last"]["id"] == row["id"] and s["last"]["merged"] == 1
    assert [f["fact"] for f in client.get("/api/memory").get_json()["facts"]] == ["No AWS."]
    r = client.post(f"/api/memory/tidy/{row['id']}/undo")
    assert r.status_code == 200 and r.get_json()["restored"] == 2 and r.get_json()["last"] is None
    assert len(client.get("/api/memory").get_json()["facts"]) == 2
    assert client.post(f"/api/memory/tidy/{row['id']}/undo").status_code == 404
