"""A feed (Simplify) job whose posting is on Greenhouse/Lever/Ashby applies with autopilot as a job
of that board (jobarr/feedlink.py). Built-in boards plus a made-up companion; no network."""

from __future__ import annotations

import json

import pytest

from jobarr import autopilot, db, feedlink, plugins, runs
from jobarr.app import create_app
from tests.conftest import EXT_HEADERS as H, companion_cfg, insert_job
from tests.test_autopilot import _run

GH = "https://job-boards.greenhouse.io/opensesame/jobs/8418272?utm_source=Simplify"


@pytest.fixture
def web(cfg, builtins, monkeypatch, with_profile):
    c = companion_cfg(cfg)
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    monkeypatch.setenv("JOBHUB_EXTENSION_KEY", "k")
    app = create_app(c)
    app.config["TESTING"] = True
    client = app.test_client()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    return c, client


def _feed(cfg, url=GH, job_id="f1"):
    insert_job(cfg, ats="simplify", company="open sesame", company_name="Open Sesame",
               job_id=job_id, title="Intern", url=url, raw=json.dumps({"id": job_id}))


def _ready_feed_run(cfg, job_id="f1"):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return _run(cfg, conn, "done", job_id=job_id, source="simplify", company="open sesame")
    finally:
        conn.close()


def _status(cfg, ats, company, job_id):
    conn = db.read_conn(cfg.db_path)
    try:
        r = db.get_job(conn, ats, company, job_id)
        return r["user_status"] if r else None
    finally:
        conn.close()


NATIVE = ("greenhouse", "opensesame", "8418272")



def test_request_links_and_queue_hands_over_board_job(web):
    cfg, c = web
    assert feedlink.target_for(GH) == {"ats": "greenhouse", "company": "opensesame", "job_id": "8418272"}
    _feed(cfg)
    run = _ready_feed_run(cfg)
    # before: the run page offers autopilot through the board's source
    d = c.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert d["source"] == "simplify" and d["apply_source"] == "greenhouse"
    r = c.post("/api/autopilot/simplify/f1/request")
    assert r.status_code == 200, r.get_json()
    assert (r.get_json()["source"], r.get_json()["job_id"]) == ("greenhouse", "8418272")
    # the run moved to the board job; the page now sees an apply source with a pending request
    d = c.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert (d["source"], d["job_id"], d["apply_source"], d["autoapply"]) == (
        "greenhouse", "8418272", "greenhouse", "pending")
    # the extension's queue
    q = c.get("/api/ext/greenhouse/queue", headers=H).get_json()
    assert q["next"]["source"] == "greenhouse" and q["next"]["job_id"] == "8418272"
    assert q["next"]["url"] == GH
    stamp = q["next"]["requested_at"]
    # claim + applied report flow back to both rows and the run
    conn = runs.connect(cfg.runs.runs_db)
    try:
        ok, why = autopilot.claim(conn, cfg, "greenhouse", "8418272", run["id"], stamp)
    finally:
        conn.close()
    assert ok, why
    r = c.post("/api/ext/greenhouse/queue/8418272", headers=H,
               json={"result": "applied", "requested_at": stamp})
    assert r.get_json()["status"] == "applied"
    assert _status(cfg, *NATIVE) == "applied"
    assert _status(cfg, "simplify", "open sesame", "f1") == "applied"
    d = c.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert d["autoapply"] == "applied" and d["user_status"] == "applied"
    # one application in the tracker, under the board key
    conn = runs.connect(cfg.runs.runs_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 1
    finally:
        conn.close()
    # and a second request is refused
    assert c.post("/api/autopilot/simplify/f1/request").status_code == 409


def test_existing_native_job_is_reused(web):
    cfg, c = web
    insert_job(cfg, ats="greenhouse", company="opensesame", company_name="Open Sesame",
               job_id="8418272", title="Intern", url="https://job-boards.greenhouse.io/opensesame/jobs/8418272")
    _feed(cfg)
    _ready_feed_run(cfg)
    assert c.post("/api/autopilot/simplify/f1/request").status_code == 200
    conn = db.read_conn(cfg.db_path)
    try:
        n = conn.execute("SELECT COUNT(*), MIN(status) FROM jobs WHERE ats='greenhouse'").fetchone()
        assert tuple(n) == (1, "active"), "no second row; the real one stays active"
    finally:
        conn.close()
    # applied natively already: no new request
    c.post("/api/jobs/status", json={"ats": "greenhouse", "company": "opensesame",
                                     "job_id": "8418272", "value": "applied"})
    _feed(cfg, job_id="f2")
    assert c.post("/api/autopilot/simplify/f2/request").status_code == 409


def test_mirror_is_hidden_and_runs_stay_in_jobs_list_and_unlink_restores(web):
    cfg, c = web
    _feed(cfg)
    run = _ready_feed_run(cfg)
    c.post("/api/autopilot/simplify/f1/request")
    conn = db.read_conn(cfg.db_path)
    try:
        assert db.get_job(conn, *NATIVE)["status"] == "closed"
    finally:
        conn.close()
    conn = runs.connect(cfg.runs.runs_db)
    try:
        latest = feedlink.fold_latest(conn, runs.latest_by_job(conn))
        assert latest[("simplify", "open sesame", "f1")]["id"] == run["id"]
        assert feedlink.unlink(conn, ("simplify", "open sesame", "f1"))
        assert runs.get_run(conn, run["id"])["job_ats"] == "simplify"
        assert not feedlink.unlink(conn, ("simplify", "open sesame", "f1"))
    finally:
        conn.close()


def test_custom_domain_is_404_with_a_clear_message(web):
    cfg, c = web
    _feed(cfg, url="https://careers.example.com/jobs/12345")
    r = c.post("/api/autopilot/simplify/f1/request")
    assert r.status_code == 404
    assert "isn't on a job board" in r.get_json()["error"]
    run = _ready_feed_run(cfg)
    d = c.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert d["apply_source"] is None
    assert c.post("/api/autopilot/simplify/nope/request").status_code == 404


def test_target_for_lever_ashby_and_non_boards(builtins):
    u = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    assert feedlink.target_for(f"https://jobs.lever.co/Acme/{u.upper()}?lever-source=Simplify") == {
        "ats": "lever", "company": "acme", "job_id": u}
    assert feedlink.target_for(f"https://jobs.ashbyhq.com/acme/{u}")["ats"] == "ashby"
    assert feedlink.target_for("https://job-boards.greenhouse.io/acme") is None  # no job id
    assert feedlink.target_for("https://example.com/x") is None


def test_jobs_list_shows_feed_job_on_its_board_and_hides_the_twin(web):
    cfg, c = web
    _feed(cfg)
    _feed(cfg, url="https://example.com/careers/1", job_id="f2")
    _ready_feed_run(cfg)
    rows = {r["job_id"]: r for r in c.get("/api/jobs?status=all&use_filters=0&within=all").get_json()["rows"]}
    assert rows["f1"]["board"] == "greenhouse" and rows["f1"]["autopilot_ready"] is True
    assert rows["f2"]["board"] == "other" and rows["f2"]["autopilot_ready"] is False
    assert rows["f1"]["autoapply"] is None
    assert c.post("/api/autopilot/simplify/f1/request").status_code == 200
    got = c.get("/api/jobs?status=all&use_filters=0&within=all&board=greenhouse").get_json()["rows"]
    # the board's closed copy stays hidden; the feed row carries the autopilot status
    assert [(r["source"], r["job_id"]) for r in got] == [("simplify", "f1")]
    assert got[0]["autoapply"] == "pending" and got[0]["run"]["status"] == "done"
