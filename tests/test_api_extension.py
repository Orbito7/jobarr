"""The generic extension API, /api/ext/<source>/... and /api/ext/runs/<id>/..., on the demo
adapter (examples/adapter-demo): bearer-key auth, the 503 for a source with no adapter, the
reply shapes, ingest and the queue routes. An adapter's own cases are in its own tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobarr import autopilot, db, ext_contract, runs
from jobarr.app import create_app
from tests.conftest import (DEMO_JOB, EXT_HEADERS, ext_client, finish_last_run, switch_plugin,
                            insert_job, ready_demo_run, run_rows, send_job, with_adapter)
from tests.test_api_runs import ACME, _make_run, _write_snapshot

H = EXT_HEADERS
JID = DEMO_JOB["job_id"]
JOB = DEMO_JOB

# Every source-scoped route, as (method, path with {source}).
SOURCE_ROUTES = [
    ("POST", "/api/ext/{source}/postings"),
    ("GET", "/api/ext/{source}/jobs?ids=1"),
    ("GET", "/api/ext/{source}/ready"),
    ("GET", "/api/ext/{source}/queue"),
    ("GET", "/api/ext/{source}/answers/1"),
    ("POST", "/api/ext/{source}/queue/1"),
    ("POST", "/api/ext/{source}/queue/1/progress"),
    ("POST", "/api/ext/{source}/queue/1/requeue"),
    ("POST", "/api/ext/{source}/queue/1/ignore"),
    ("GET", "/api/ext/{source}/x/anything"),
    ("POST", "/api/ext/{source}/x/fill-plan"),
]


_client, _send, _runs = ext_client, send_job, run_rows


def _job(cfg, source="demo", job_id=JID):
    conn = db.read_conn(cfg.db_path)
    try:
        r = conn.execute("SELECT * FROM jobs WHERE ats=? AND job_id=?", (source, job_id)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def _row(cfg, source="demo", job_id=JID):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return autopilot.get_row(conn, source, job_id)
    finally:
        conn.close()


def _sql(cfg, sql, *args):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        conn.execute(sql, args)
    finally:
        conn.close()


_finish, _ready_run = finish_last_run, ready_demo_run


def _queue(c, query=""):
    r = c.get(f"/api/ext/demo/queue{query}", headers=H)
    assert r.status_code == 200
    return r.get_json()


def _result(c, job_id, result, **kw):
    return c.post(f"/api/ext/demo/queue/{job_id}", headers=H, json={"result": result, **kw})


# ---------------------------------------------------------------- auth and sources
def test_ping_lists_sources(ext):
    assert ext.get("/api/ext/ping", headers=H).get_json() == {
        "ok": True, "api": 1, "features": list(ext_contract.FEATURES), "sources": ["demo"],
        "autopilot_settings": {"submit_when_ready": "visible", "daily_limit": 25}}


def test_ping_with_no_adapter_lists_none(cfg, monkeypatch):
    c = _client(cfg, monkeypatch)
    assert c.get("/api/ext/ping", headers=H).get_json() == {
        "ok": True, "api": 1, "features": list(ext_contract.FEATURES), "sources": [],
        "autopilot_settings": {"submit_when_ready": "visible", "daily_limit": 25}}


def test_no_key_set_is_503(demo, monkeypatch):
    monkeypatch.delenv("JOBHUB_EXTENSION_KEY", raising=False)
    c = create_app(demo).test_client()
    # ping too, as before this part (preflight C10)
    for path in ("/api/ext/ping", "/api/ext/demo/queue", "/api/ext/runs/1/review"):
        r = c.get(path, headers=H)
        assert r.status_code == 503
        assert r.get_json() == {"ok": False, "error": "Extension key isn't set on the server."}


def test_wrong_key_is_401(ext):
    for headers in ({"Authorization": "Bearer nope"}, {}):
        for method, path in SOURCE_ROUTES + [("GET", "/api/ext/ping"),
                                             ("GET", "/api/ext/runs/1/review")]:
            r = ext.open(path.format(source="demo"), method=method, headers=headers, json={})
            assert r.status_code == 401, path
            assert r.get_json() == {"ok": False, "error": "Extension key rejected."}


def test_unloaded_source_is_503_not_404(ext):
    # Review Focus 3: the extension resends after a 503 but drops a 404 for good
    for method, path in SOURCE_ROUTES:
        r = ext.open(path.format(source="nope"), method=method, headers=H, json={"result": "applied"})
        assert r.status_code == 503, path
        assert r.get_json() == {"ok": False, "error": 'No adapter loaded for "nope".'}


def test_an_applied_report_for_an_unloaded_source_is_503(cfg, monkeypatch, with_profile):
    c = _client(cfg, monkeypatch)  # no adapter loaded at all
    r = c.post(f"/api/ext/demo/queue/{JID}", headers=H, json={"result": "applied"})
    assert r.status_code == 503
    assert r.get_json()["error"] == 'No adapter loaded for "demo".'


# ---------------------------------------------------------------- abilities (plug-in API 2)
def _with_board(cfg):
    """`cfg` whose plug-ins folder holds the demo (an extension source) and `board` (fetch only)."""
    import dataclasses
    from jobarr import plugins
    root = Path(cfg.repo_path).parent / "adapters"
    (root / "board").mkdir(parents=True)
    (root / "board" / "__init__.py").write_text(
        "class P:\n    api = 2\n    key = 'board'\n    label = 'Board'\n    autopilot = True\n"
        "    def fetch(self, target):\n        return []\nPLUGIN = P()\n")
    (root / "demo").symlink_to(Path(__file__).resolve().parents[1] / "examples" / "adapter-demo" / "demo",
                               target_is_directory=True)
    out = dataclasses.replace(cfg, adapters_dir=str(root))
    reg = plugins.load(out)
    assert sorted(reg.keys()) == ["board", "demo"], reg.errors
    return out


def test_ping_lists_extension_sources_only(cfg, monkeypatch, with_profile):
    c = _client(_with_board(cfg), monkeypatch)
    r = c.get("/api/ext/ping", headers=H)
    assert r.get_json() == {
        "ok": True, "api": 1, "features": list(ext_contract.FEATURES), "sources": ["demo"],
        "autopilot_settings": {"submit_when_ready": "visible", "daily_limit": 25}}


def test_a_board_without_ingest_answers_404_on_source_routes(cfg, monkeypatch, with_profile):
    c = _client(_with_board(cfg), monkeypatch)
    for method, path in SOURCE_ROUTES[:-2]:
        r = c.open(path.format(source="board"), method=method, headers=H, json={"result": "applied"})
        assert r.status_code == 404, path
        assert r.get_json() == {"ok": False, "error": "Board takes no jobs from the extension."}
    assert c.post("/api/ext/nope/postings", headers=H, json={}).status_code == 503


def test_runs_routes_answer_only_for_extension_sources(cfg, monkeypatch, with_profile):
    both = _with_board(cfg)
    c = _client(both, monkeypatch)
    rid = _make_run(both, "done", job={"ats": "board", "company": "acme", "job_id": "1"})["id"]
    assert c.get(f"/api/ext/runs/{rid}/review", headers=H).status_code == 404


def test_send_without_autopilot_asks_for_no_apply(cfg, monkeypatch, with_profile):
    c2 = with_adapter(cfg, "quiet", body=(
        "autopilot = False\n"
        "def ingest(self, payload):\n"
        "    return payload\n"))
    c = _client(c2, monkeypatch)
    r = _send(c, source="quiet")
    assert r.status_code == 200 and r.get_json()["requested_at"] is None
    assert _row(c2, "quiet", JID) is None


# ---------------------------------------------------------------- postings (ingest)
def test_send_creates_job_run_and_request(ext, demo):
    r = _send(ext)
    assert r.status_code == 200
    d = r.get_json()
    assert set(d) == {"ok", "job_id", "posting_id", "title", "organization", "sent", "state",
                      "requested_at"}
    assert d["ok"] and d["sent"] is True
    assert d["job_id"] == d["posting_id"] == JID
    assert (d["title"], d["organization"]) == ("Data Intern", "Acme Corp")
    assert d["state"]["state"] == "tailoring"
    rows = _runs(demo)
    assert len(rows) == 1 and (rows[0]["job_ats"], rows[0]["job_id"]) == ("demo", JID)
    assert d["requested_at"] == _row(demo)["requested_at"]
    assert _row(demo)["status"] == "pending"


def test_ingested_job_is_stored_as_announced(ext, demo):
    _send(ext)
    job = _job(demo)
    assert job["notified"] == 1
    assert (job["ats"], job["company"], job["company_name"], job["title"], job["url"],
            job["location"], job["status"]) == (
        "demo", "acme", "Acme Corp", "Data Intern", JOB["url"], "Metropolis", "active")
    raw = json.loads(job["raw"])
    assert raw == {"description": JOB["description"],
                   "demo": {"deadline": "2026-12-01", "ref": "REF-100"}}


def test_send_again_updates_but_keeps_identity_and_other_raw(ext, demo):
    _send(ext)
    # data the job gained since (another raw key, a key inside the adapter's own dict)
    w = db.write_conn(demo.db_path)
    try:
        raw = json.loads(_job(demo)["raw"])
        raw["jobhub_pasted_description"] = "pasted"
        raw["demo"]["old"] = "kept"
        w.execute("UPDATE jobs SET raw=?, notified=0, posted_at='2020-01-01', first_seen='f'"
                  " WHERE ats='demo'", (json.dumps(raw),))
        w.commit()
    finally:
        w.close()
    r = _send(ext, company="other-slug", organization="Renamed Inc", url="https://e.x/new",
              title="Data Intern II", location="", description="New text.", ref="REF-2")
    assert r.status_code == 200 and r.get_json()["sent"] is False
    job = _job(demo)
    # kept: the slug (runs are keyed on it), the names and url it was stored with, first seen
    assert (job["company"], job["company_name"], job["url"], job["posted_at"], job["first_seen"]) == (
        "acme", "Acme Corp", JOB["url"], "2020-01-01", "f")
    # updated: the title; the location only when the new one isn't blank
    assert (job["title"], job["location"], job["notified"]) == ("Data Intern II", "Metropolis", 1)
    raw = json.loads(job["raw"])
    assert raw["description"] == "New text."
    assert raw["jobhub_pasted_description"] == "pasted"
    assert raw["demo"] == {"deadline": "2026-12-01", "ref": "REF-2", "old": "kept"}


def test_send_again_does_not_queue(ext, demo):
    first = _send(ext).get_json()
    second = _send(ext).get_json()
    assert second["sent"] is False and second["state"]["run_id"] == first["state"]["run_id"]
    assert len(_runs(demo)) == 1


def test_ingest_error_becomes_its_status(ext, demo):
    r = _send(ext, title="")
    assert r.status_code == 400
    assert r.get_json() == {"ok": False, "error": "The job needs a title."}
    r = ext.post("/api/ext/demo/postings", headers=H, data="not json",
                 content_type="application/json")
    assert r.status_code == 400 and r.get_json()["error"] == "Send the job as a JSON object."
    assert _job(demo) is None and _runs(demo) == []


def test_ingest_error_status_is_the_adapters(cfg, monkeypatch, with_profile):
    c2 = with_adapter(cfg, "teapot", body=(
        "def ingest(self, payload):\n"
        "    from jobarr.plugin_api import PluginError\n"
        "    raise PluginError('Too big.', 413)\n"))
    c = _client(c2, monkeypatch)
    r = c.post("/api/ext/teapot/postings", headers=H, json={})
    assert r.status_code == 413 and r.get_json() == {"ok": False, "error": "Too big."}


def test_body_over_3mb_is_413(ext, demo):
    r = _send(ext, description="x" * (3 * 1024 * 1024 + 8192))
    assert r.status_code == 413 and r.get_json()["error"] == "Posting is too large."
    assert _job(demo) is None


def test_no_description_is_409(ext, demo):
    r = _send(ext, description="   ")
    # the demo refuses a blank one itself; a job jobhub can't read a JD from is a 409
    assert r.status_code == 400
    from jobarr import run_queue
    from jobarr.jd import ExtractedJD
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(run_queue, "extract_jd",
                            lambda row, c: ExtractedJD(text="", source="x", needs_paste=True))
        r = _send(ext)
    finally:
        monkeypatch.undo()
    assert r.status_code == 409
    assert r.get_json() == {"ok": False,
                            "error": "Jobarr couldn't read a description from this posting."}
    assert _runs(demo) == [] and _row(demo) is None


def test_send_without_a_profile_is_409_with_its_code(demo, monkeypatch):
    c = _client(demo, monkeypatch)
    r = _send(c)
    assert r.status_code == 409
    assert r.get_json()["code"] == "profile_incomplete"
    assert _runs(demo) == []


def test_import_only_adapter_does_not_join_the_queue(cfg, monkeypatch, with_profile):
    c2 = with_adapter(cfg, "plain", body="autopilot = False")
    c = _client(c2, monkeypatch)
    r = c.post("/api/ext/plain/postings", headers=H, json={**JOB, "extra": {"k": "v"}})
    assert r.status_code == 200
    d = r.get_json()
    assert d["sent"] is True and d["requested_at"] is None
    assert d["job_id"] == d["posting_id"] == JID
    assert _row(c2, "plain") is None
    assert json.loads(_job(c2, "plain")["raw"])["plain"] == {"k": "v"}
    assert _job(c2, "plain")["notified"] == 1


def test_a_bad_ingest_result_is_refused(cfg, monkeypatch, with_profile):
    c2 = with_adapter(cfg, "junk", body="def ingest(self, payload):\n    return {'title': 'x'}\n")
    c = _client(c2, monkeypatch)
    r = c.post("/api/ext/junk/postings", headers=H, json={})
    assert r.status_code == 500
    assert r.get_json()["ok"] is False
    assert _job(c2, "junk", "") is None


# ---------------------------------------------------------------- jobs, ready, queue
def test_jobs_states(ext, demo):
    _send(ext)
    r = ext.get(f"/api/ext/demo/jobs?ids={JID},999", headers=H)
    assert r.status_code == 200
    jobs = r.get_json()["jobs"]
    assert list(jobs) == [JID]
    assert jobs[JID]["state"] == "tailoring" and jobs[JID]["queue"]["state"] == "tailoring"
    ids = ",".join(str(i) for i in range(201))
    assert ext.get(f"/api/ext/demo/jobs?ids={ids}", headers=H).status_code == 400


def test_ext_jobs_includes_queue_state(ext, demo):
    _send(ext)
    _finish(demo, "skipped", fit=3)
    j = ext.get(f"/api/ext/demo/jobs?ids={JID}", headers=H).get_json()["jobs"][JID]
    assert j["state"] == "skipped"
    assert j["queue"]["state"] == "low_fit" and j["queue"]["label"] == "Skipped · low fit 3/10"
    _sql(demo, "DELETE FROM autopilot")
    j = ext.get(f"/api/ext/demo/jobs?ids={JID}", headers=H).get_json()["jobs"][JID]
    assert j["queue"] is None


def test_ready_lists_newest_first(ext, demo):
    _send(ext)
    _send(ext, job_id="101")
    d = ext.get("/api/ext/demo/ready", headers=H).get_json()
    assert d["ok"] and [j["job_id"] for j in d["jobs"]] == ["101", JID]
    assert [j["posting_id"] for j in d["jobs"]] == ["101", JID]
    j = d["jobs"][0]
    assert set(j) == {"job_id", "posting_id", "title", "organization", "user_status", "state"}
    assert j["state"]["state"] == "tailoring"


def test_ready_lists_only_its_source(ext, demo):
    insert_job(demo)
    _make_run(demo, "done", job=ACME)
    assert ext.get("/api/ext/demo/ready", headers=H).get_json()["jobs"] == []


def test_queue_shape(ext, demo):
    _send(ext)
    d = _queue(ext)
    assert set(d) == {"ok", "next", "waiting", "needs_answers", "held_up", "stopped", "limit"}
    assert d["next"] is None
    assert [(w["job_id"], w["posting_id"]) for w in d["waiting"]] == [(JID, JID)]


def test_ready_job_is_next(ext, demo):
    _ready_run(demo, ext)
    nxt = _queue(ext)["next"]
    assert nxt["job_id"] == nxt["posting_id"] == JID and nxt["attempts"] == 0


def test_skip_param_and_handed_off_still_work(ext, demo):
    _ready_run(demo, ext)
    assert _queue(ext, f"?skip={JID},999")["next"] is None
    many = ",".join(str(i) for i in range(201))
    assert ext.get(f"/api/ext/demo/queue?skip={many}", headers=H).status_code == 400
    r = _result(ext, JID, "handed_off", error="x")
    assert r.get_json()["status"] == "held_up" and _row(demo)["held_step"] is None


def test_send_returns_requested_at_and_queue_carries_it(ext, demo):
    d = _send(ext).get_json()
    assert d["requested_at"] == _row(demo)["requested_at"]
    assert _queue(ext)["waiting"][0]["requested_at"] == d["requested_at"]


# ---------------------------------------------------------------- result reports
def test_replies_carry_job_id_and_posting_id(ext, demo):
    _ready_run(demo, ext)
    d = _result(ext, JID, "failed", error="slow").get_json()
    assert d == {"ok": True, "job_id": JID, "posting_id": JID, "status": "pending"}
    d = _result(ext, "777", "cancelled").get_json()
    assert d == {"ok": True, "job_id": "777", "posting_id": "777", "status": None}
    _sql(demo, "UPDATE autopilot SET requested_at='2026-01-02T00:00:00+00:00'")
    d = _result(ext, JID, "cancelled", requested_at="2026-01-01T00:00:00+00:00").get_json()
    assert d == {"ok": True, "job_id": JID, "posting_id": JID, "ignored": True, "status": "pending"}


def test_applied_marks_job_and_leaves_queue(ext, demo):
    _ready_run(demo, ext)
    r = _result(ext, JID, "applied")
    assert r.status_code == 200 and r.get_json()["status"] == "applied"
    assert _row(demo)["status"] == "applied"
    assert _job(demo)["user_status"] == "applied"
    assert _queue(ext)["next"] is None
    _send(ext)
    assert _row(demo)["status"] == "applied"


def test_applied_reuses_jobs_status_path(ext, demo, monkeypatch):
    import jobarr.api_extension as api_extension
    seen = []
    real = api_extension.set_job_status
    monkeypatch.setattr(api_extension, "set_job_status",
                        lambda *a, **k: (seen.append((a[1:], k)), real(*a, **k)))
    _ready_run(demo, ext)
    _result(ext, JID, "applied")
    assert seen == [(("demo", "acme", JID, "applied"), {"via": "autopilot"})]


def test_result_validation(ext, demo):
    _send(ext)
    for body in ({"result": "nope"}, {}, {"result": "failed", "error": 3},
                 {"result": "failed", "final": "yes"}, {"result": "cancelled", "requested_at": 5},
                 {"result": "held_up", "step": 5}, {"result": "held_up", "step": "x" * 41}):
        assert ext.post(f"/api/ext/demo/queue/{JID}", headers=H, json=body).status_code == 400
    assert _result(ext, "999999", "applied").status_code == 404


def test_cancel_and_handoff_without_a_job_are_ignored(ext):
    for res in ("cancelled", "handed_off", "failed"):
        r = _result(ext, "777777", res)
        assert r.status_code == 200 and r.get_json()["status"] is None


def test_stale_withdraw_is_ignored_after_a_new_send(ext, demo):
    _ready_run(demo, ext)
    _sql(demo, "UPDATE autopilot SET requested_at='2026-01-02T00:00:00+00:00'")
    for res, kw in (("cancelled", {}), ("handed_off", {}), ("failed", {"final": True})):
        r = _result(ext, JID, res, requested_at="2026-01-01T00:00:00+00:00", **kw)
        assert r.status_code == 200 and r.get_json()["ignored"] is True
        assert _row(demo)["status"] == "pending", res
    r = _result(ext, JID, "cancelled", requested_at="2026-01-02T00:00:00+00:00").get_json()
    assert r["status"] == "cancelled" and "ignored" not in r


def test_held_up_report_with_step(ext, demo):
    _ready_run(demo, ext)
    r = _result(ext, JID, "held_up", error="jobhub: the site wouldn't save", step="package-save")
    assert r.status_code == 200 and r.get_json()["status"] == "held_up"
    q = _queue(ext)
    assert [(h["job_id"], h["reason"], h["step"]) for h in q["held_up"]] == [
        (JID, "the site wouldn't save", "package-save")]


def test_reports_do_not_cross_sources(cfg, monkeypatch, with_profile):
    # Review Focus 1, through the routes: the same job id under two sources
    c2 = with_adapter(cfg, "other", body=(
        "def ingest(self, payload):\n"
        "    return dict(payload, extra={})\n"))
    import dataclasses
    from jobarr import plugins
    both = dataclasses.replace(c2)
    # load the demo adapter beside it
    demo_dir = Path(__file__).resolve().parents[1] / "examples" / "adapter-demo" / "demo"
    (Path(c2.adapters_dir) / "demo").symlink_to(demo_dir, target_is_directory=True)
    plugins.load(both)
    c = _client(both, monkeypatch)
    assert _send(c).status_code == 200
    assert _send(c, source="other").status_code == 200
    assert _result(c, JID, "cancelled").get_json()["status"] == "cancelled"
    assert _row(both, "other")["status"] == "pending"


# ---------------------------------------------------------------- requeue, ignore
def test_requeue_resets_held_up_row(ext, demo):
    _ready_run(demo, ext)
    _sql(demo, "UPDATE autopilot SET status='held_up', last_error='x', attempts=2,"
               " requested_at='2000-01-01T00:00:00+00:00'")
    r = ext.post(f"/api/ext/demo/queue/{JID}/requeue", headers=H)
    assert r.status_code == 200
    row = _row(demo)
    assert r.get_json() == {"ok": True, "requested_at": row["requested_at"]}
    assert (row["status"], row["attempts"]) == ("pending", 0)


def test_requeue_applied_409_and_unknown_404(ext, demo):
    _ready_run(demo, ext)
    _sql(demo, "UPDATE autopilot SET status='applied'")
    assert ext.post(f"/api/ext/demo/queue/{JID}/requeue", headers=H).status_code == 409
    assert ext.post("/api/ext/demo/queue/999999/requeue", headers=H).status_code == 404


def test_ignore_and_undo_keeps_held_up(ext, demo):
    _ready_run(demo, ext)
    _result(ext, JID, "held_up", error="x", step="package-save")
    r = ext.post(f"/api/ext/demo/queue/{JID}/ignore", headers=H, json={"ignored": True})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "user_status": "ignored"}
    assert _job(demo)["user_status"] == "ignored" and _queue(ext)["held_up"] == []
    r = ext.post(f"/api/ext/demo/queue/{JID}/ignore", headers=H, json={"ignored": False})
    assert r.get_json() == {"ok": True, "user_status": ""}
    assert _row(demo)["status"] == "held_up"
    assert [h["job_id"] for h in _queue(ext)["held_up"]] == [JID]


def test_ignore_bad_requests(ext, demo):
    assert ext.post("/api/ext/demo/queue/999999/ignore", headers=H,
                    json={"ignored": True}).status_code == 404
    _ready_run(demo, ext)
    assert ext.post(f"/api/ext/demo/queue/{JID}/ignore", headers=H,
                    json={"ignored": "yes"}).status_code == 400


# ---------------------------------------------------------------- runs/<id>
def test_review_answers_and_warnings_ok(ext, demo):
    run = _ready_run(demo, ext, questions=["Q1?"], warnings=["w"])
    r = ext.get(f"/api/ext/runs/{run['id']}/review", headers=H)
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "run_id": run["id"], "questions": ["Q1?"],
                            "warnings": ["w"], "warnings_ok": False}
    r = ext.post(f"/api/ext/runs/{run['id']}/warnings-ok", headers=H)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    r = ext.post(f"/api/ext/runs/{run['id']}/answers", headers=H, json={"answers": ["Yes"]})
    assert r.status_code == 201
    new = r.get_json()["run_id"]
    assert set(r.get_json()) == {"ok", "run_id"}
    rev = [x for x in _runs(demo) if x["id"] == new][0]
    assert rev["kind"] == "revise" and rev["parent_id"] == run["id"]
    r = ext.post(f"/api/ext/runs/{run['id']}/answers", headers=H, json={"answers": ["a", "b"]})
    assert r.status_code in (400, 409)


def test_answers_keep_their_messages(ext, demo):
    run = _ready_run(demo, ext, questions=["Q1?", "Q2?"])
    r = ext.post(f"/api/ext/runs/{run['id']}/answers", headers=H, json={"answers": ["Yes"]})
    assert r.status_code == 400 and r.get_json() == {"ok": False, "error": "Send one answer per question."}
    assert ext.get("/api/ext/runs/999/review", headers=H).status_code == 404


def test_files_resume_and_cover(ext, demo):
    run = _ready_run(demo, ext)
    r = ext.get(f"/api/ext/runs/{run['id']}/files/resume", headers=H)
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data == b"%PDF-resume"
    # <ShortName>Resume<stem>.pdf, from the Profile and file_stem(org, title)
    assert "attachment" in r.headers["Content-Disposition"]
    assert "filename=JordanResumeAcmeD.pdf" in r.headers["Content-Disposition"]
    r = ext.get(f"/api/ext/runs/{run['id']}/files/cover", headers=H)
    assert r.data == b"%PDF-cover"
    assert "filename=JordanCoverLetterAcmeD.pdf" in r.headers["Content-Disposition"]
    for which in ("other", "transcript"):
        assert ext.get(f"/api/ext/runs/{run['id']}/files/{which}", headers=H).status_code == 404


def test_files_use_the_adapters_doc_prefix_setting(demo, monkeypatch, with_profile):
    """An adapter's `doc_prefix` setting names its documents (as it names them on its site)."""
    import dataclasses
    c = _client(dataclasses.replace(demo, adapters={"demo": {"doc_prefix": "Sam"}}), monkeypatch)
    run = _ready_run(demo, c)
    r = c.get(f"/api/ext/runs/{run['id']}/files/resume", headers=H)
    assert "filename=SamResumeAcmeD.pdf" in r.headers["Content-Disposition"]


def test_files_only_for_the_current_run(ext, demo):
    run = _ready_run(demo, ext)
    row = {k: v for k, v in run.items() if k != "id"}
    row["status"] = "queued"
    _sql(demo, f"INSERT INTO runs ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
         *row.values())
    r = ext.get(f"/api/ext/runs/{run['id']}/files/resume", headers=H)
    assert r.status_code == 409 and r.get_json() == {"ok": False, "error": "Not ready yet."}


def test_runs_routes_refuse_a_feed_run(ext, demo):
    # Review Focus 5: the extension key reaches only runs whose source has a loaded adapter
    insert_job(demo)
    feed = _make_run(demo, "done", job=ACME)
    feed_run = feed["id"]
    _write_snapshot(demo, feed, questions=["Q?"], warnings=["w"])
    out = Path(demo.repo_path) / feed["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "R.pdf").write_bytes(b"%PDF")
    (out / "C.pdf").write_bytes(b"%PDF")
    assert ext.get(f"/api/ext/runs/{feed_run}/review", headers=H).status_code == 404
    assert ext.post(f"/api/ext/runs/{feed_run}/answers", headers=H,
                    json={"answers": ["a"]}).status_code == 404
    assert ext.post(f"/api/ext/runs/{feed_run}/warnings-ok", headers=H).status_code == 404
    assert ext.get(f"/api/ext/runs/{feed_run}/files/resume", headers=H).status_code == 404


def test_runs_routes_refuse_a_run_of_an_unloaded_source(ext, demo):
    insert_job(demo, ats="gone", company="acme", job_id="5")
    run = _make_run(demo, "done", job={"ats": "gone", "company": "acme", "job_id": "5"})
    _write_snapshot(demo, run, questions=["Q?"])
    assert ext.get(f"/api/ext/runs/{run['id']}/review", headers=H).status_code == 404
    assert ext.get(f"/api/ext/runs/{run['id']}/files/cover", headers=H).status_code == 404


# ---------------------------------------------------------------- the adapter's own routes
WEB = '''
from flask import Blueprint, jsonify, request


def blueprint(core):
    bp = Blueprint("web", __name__)

    @bp.post("/echo")
    def echo():
        return jsonify({"ok": True, "got": request.get_json(), "base": core.settings("webby")})

    return bp
'''


@pytest.fixture
def blueprint_cfg(cfg):
    c2 = with_adapter(cfg, "webby")
    (Path(c2.adapters_dir) / "webby" / "web.py").write_text(WEB, encoding="utf-8")
    return c2


def test_adapter_blueprint_is_mounted_under_x(blueprint_cfg, monkeypatch):
    c = _client(blueprint_cfg, monkeypatch)
    r = c.post("/api/ext/webby/x/echo", headers=H, json={"a": 1})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "got": {"a": 1}, "base": {}}
    # a path the adapter doesn't have
    assert c.post("/api/ext/webby/x/nope", headers=H, json={}).status_code == 404


def test_adapter_blueprint_needs_the_key(blueprint_cfg, monkeypatch):
    c = _client(blueprint_cfg, monkeypatch)
    for headers in ({}, {"Authorization": "Bearer nope"}):
        assert c.post("/api/ext/webby/x/echo", headers=headers, json={}).status_code == 401
    monkeypatch.delenv("JOBHUB_EXTENSION_KEY")
    assert c.post("/api/ext/webby/x/echo", headers=H, json={}).status_code == 503


def test_x_under_an_adapter_with_no_blueprint_is_404(ext):
    r = ext.post("/api/ext/demo/x/fill-plan", headers=H, json={})
    assert r.status_code == 404 and r.get_json() == {"ok": False, "error": "Not found."}


def test_a_broken_web_module_is_reported_not_fatal(cfg, monkeypatch):
    c2 = with_adapter(cfg, "broken")
    (Path(c2.adapters_dir) / "broken" / "web.py").write_text("raise RuntimeError('nope')\n")
    application = create_app(c2)
    reg = application.config["ADAPTERS"]
    assert "broken" in reg.keys()
    assert any(e["name"] == "broken" and "nope" in e["reason"] for e in reg.errors)
    monkeypatch.setenv("JOBHUB_EXTENSION_KEY", "k")
    assert application.test_client().post("/api/ext/broken/x/a", headers=H).status_code == 404


# ---------------------------------------------------------------- a plug-in turned off
def test_postings_refused_when_off(ext, demo):
    switch_plugin(demo, "demo", False)
    r = _send(ext)
    assert r.status_code == 409
    assert r.get_json() == {"ok": False, "error": "Demo is turned off in Jobarr's Settings. "
                            "Turn it on, then send the posting again."}
    assert _job(demo) is None and _runs(demo) == [] and _row(demo) is None
    switch_plugin(demo, "demo", True)
    assert _send(ext).status_code == 200


def test_in_flight_routes_still_work_when_off(ext, demo):
    run = _ready_run(demo, ext)
    switch_plugin(demo, "demo", False)
    assert _queue(ext)["next"] is None
    assert ext.get(f"/api/ext/runs/{run['id']}/review", headers=H).status_code == 200
    assert ext.get(f"/api/ext/runs/{run['id']}/files/resume", headers=H).status_code == 200
    assert ext.get(f"/api/ext/demo/jobs?ids={JID}", headers=H).status_code == 200
    r = _result(ext, JID, "applied")
    assert r.status_code == 200 and r.get_json()["status"] == "applied"
    assert _job(demo)["user_status"] == "applied"


# ---------------------------------------------------------------- a companion on built-in boards
from tests.conftest import companion_cfg  # noqa: E402

GH_PAYLOAD = {"job_id": "77", "company": "acme", "organization": "Acme Corp",
              "title": "Platform Intern", "url": "https://boards.greenhouse.io/acme/jobs/77",
              "description": "Build platforms in Python.", "location": "Metropolis"}


@pytest.fixture
def comp_cfg(cfg, builtins):
    return companion_cfg(cfg)


@pytest.fixture
def comp(comp_cfg, monkeypatch, with_profile):
    return ext_client(comp_cfg, monkeypatch)


def test_ping_lists_built_ins_that_have_a_companion(comp):
    sources = comp.get("/api/ext/ping", headers=H).get_json()["sources"]
    assert sources == ["greenhouse", "lever", "companion"]


def test_postings_for_a_built_in_use_the_companion_ingest_with_source(comp, comp_cfg):
    r = comp.post("/api/ext/greenhouse/postings", headers=H, json=GH_PAYLOAD)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["job_id"] == "77" and body["requested_at"]  # an apply source: asks for autopilot
    stored = _job(comp_cfg, "greenhouse", "77")
    assert json.loads(stored["raw"])["greenhouse"] == {"seen_source": "greenhouse"}
    assert _row(comp_cfg, "greenhouse", "77")["status"] == "pending"
    # the other target gets its own source passed
    r = comp.post("/api/ext/lever/postings", headers=H, json={**GH_PAYLOAD, "job_id": "78"})
    assert r.status_code == 200
    assert json.loads(_job(comp_cfg, "lever", "78")["raw"])["lever"] == {"seen_source": "lever"}


def test_companion_ingest_without_a_source_parameter_is_called_plain(cfg, builtins, monkeypatch,
                                                                     with_profile):
    body = '''
class A:
    api = 2
    key = "companion"
    label = "Companion"
    extends = "greenhouse"
    autopilot = True
    def ingest(self, payload):
        return {**payload, "extra": {"plain": True}}
PLUGIN = A()
'''
    c = companion_cfg(cfg, body)
    client = ext_client(c, monkeypatch)
    assert client.post("/api/ext/greenhouse/postings", headers=H, json=GH_PAYLOAD).status_code == 200
    assert json.loads(_job(c, "greenhouse", "77")["raw"])["greenhouse"] == {"plain": True}


def test_a_built_in_without_a_companion_still_takes_no_jobs(comp):
    for path in ("postings",):
        r = comp.post(f"/api/ext/workday/{path}", headers=H, json=GH_PAYLOAD)
        assert r.status_code == 404
    assert comp.get("/api/ext/ashby/queue", headers=H).status_code == 404
    assert comp.get("/api/ext/nosuch/queue", headers=H).status_code == 503


def test_source_routes_work_for_a_built_in_with_a_companion(comp, comp_cfg):
    assert comp.post("/api/ext/greenhouse/postings", headers=H, json=GH_PAYLOAD).status_code == 200
    jobs = comp.get("/api/ext/greenhouse/jobs?ids=77", headers=H).get_json()["jobs"]
    assert "77" in jobs and "queue" in jobs["77"]
    assert comp.get("/api/ext/greenhouse/ready", headers=H).status_code == 200
    assert comp.get("/api/ext/lever/jobs?ids=77", headers=H).get_json()["jobs"] == {}
    assert comp.post("/api/ext/greenhouse/queue/77/ignore", headers=H,
                     json={"ignored": True}).status_code == 200
    assert comp.post("/api/ext/greenhouse/queue/77", headers=H,
                     json={"result": "cancelled"}).get_json()["status"] == "cancelled"
    assert comp.post("/api/ext/greenhouse/queue/77/requeue", headers=H).status_code == 200


def test_queue_carries_the_url_for_a_companion_source(comp, comp_cfg):
    assert comp.post("/api/ext/greenhouse/postings", headers=H, json=GH_PAYLOAD).status_code == 200
    _finish(comp_cfg, "done", fit=8)
    from tests.test_api_runs import _write_snapshot
    run = _runs(comp_cfg)[-1]
    _write_snapshot(comp_cfg, run)
    out = Path(comp_cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "R.pdf").write_bytes(b"%PDF")
    (out / "C.pdf").write_bytes(b"%PDF")
    nxt = comp.get("/api/ext/greenhouse/queue", headers=H).get_json()["next"]
    assert nxt and nxt["job_id"] == "77" and nxt["url"] == GH_PAYLOAD["url"]


@pytest.mark.parametrize("off", ["companion", "greenhouse"])
def test_companion_source_is_off_when_either_side_is_off(comp, comp_cfg, off):
    switch_plugin(comp_cfg, off, False)
    r = comp.post("/api/ext/greenhouse/postings", headers=H, json=GH_PAYLOAD)
    assert r.status_code == 409 and "turned off" in r.get_json()["error"]
    assert _job(comp_cfg, "greenhouse", "77") is None
    switch_plugin(comp_cfg, off, True)
    assert comp.post("/api/ext/greenhouse/postings", headers=H, json=GH_PAYLOAD).status_code == 200


def test_queue_next_is_empty_when_the_companion_is_off(comp, comp_cfg):
    assert comp.post("/api/ext/greenhouse/postings", headers=H, json=GH_PAYLOAD).status_code == 200
    switch_plugin(comp_cfg, "companion", False)
    assert comp.get("/api/ext/greenhouse/queue", headers=H).get_json()["next"] is None


# ---------------------------------------------------------------- POST .../queue/<id>/claim
def _claim(c, job_id=JID, **body):
    return c.post(f"/api/ext/demo/queue/{job_id}/claim", headers=H, json=body)


def test_claim_once_then_409_and_never_next_again(ext, demo):
    run = _ready_run(demo, ext)
    stamp = _row(demo)["requested_at"]
    r = _claim(ext, run_id=run["id"], requested_at=stamp)
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "source": "demo", "job_id": JID, "run_id": run["id"]}
    assert _row(demo)["status"] == "held_up" and _row(demo)["held_step"] == "submit-unconfirmed"
    r = _claim(ext, run_id=run["id"], requested_at=stamp)
    assert r.status_code == 409 and r.get_json()["ok"] is False
    assert _queue(ext)["next"] is None
    # confirmation ends it
    assert _result(ext, JID, "applied").get_json()["status"] == "applied"


def test_claim_refused_after_stop_or_wrong_run_or_bad_body(ext, demo):
    run = _ready_run(demo, ext)
    assert _claim(ext).status_code == 400
    assert _claim(ext, run_id="1").status_code == 400
    assert _claim(ext, run_id=run["id"]).status_code == 400  # no requested_at
    assert _claim(ext, run_id=run["id"], requested_at="").status_code == 400
    stamp = _row(demo)["requested_at"]
    assert _claim(ext, run_id=run["id"] + 1, requested_at=stamp).status_code == 409
    assert _row(demo)["status"] == "pending"
    assert _result(ext, JID, "cancelled").status_code == 200
    assert _claim(ext, run_id=run["id"], requested_at=stamp).status_code == 409
    assert _row(demo)["status"] == "cancelled"


def test_claim_refused_with_open_questions_or_warnings(ext, demo):
    run = _ready_run(demo, ext, questions=["Which project?"])
    assert _claim(ext, run_id=run["id"], requested_at=_row(demo)["requested_at"]).status_code == 409
    assert _row(demo)["status"] == "pending"


def test_claim_refused_with_check_warnings(ext, demo):
    run = _ready_run(demo, ext, warnings=["R.pdf: 2 pages"])
    assert _claim(ext, run_id=run["id"], requested_at=_row(demo)["requested_at"]).status_code == 409
    assert _row(demo)["status"] == "pending"


def test_claim_refused_when_the_plugin_is_off(ext, demo):
    run = _ready_run(demo, ext)
    switch_plugin(demo, "demo", False)
    assert _claim(ext, run_id=run["id"], requested_at=_row(demo)["requested_at"]).status_code == 409
    assert _row(demo)["status"] == "pending"


def test_claim_needs_the_exact_current_stamp(ext, demo):
    run = _ready_run(demo, ext)
    assert _claim(ext, run_id=run["id"]).status_code == 400
    assert _claim(ext, run_id=run["id"], requested_at=5).status_code == 400
    r = _claim(ext, run_id=run["id"], requested_at="1999-01-01T00:00:00+00:00")
    assert r.status_code == 409 and r.get_json()["error"] == "Request is stale."
    assert _row(demo)["status"] == "pending"


def test_claim_lock_survives_requeue_cancel_and_a_new_send(ext, demo):
    run = _ready_run(demo, ext)
    stamp = _row(demo)["requested_at"]
    assert _claim(ext, run_id=run["id"], requested_at=stamp).status_code == 200
    before = _row(demo)
    r = ext.post(f"/api/ext/demo/queue/{JID}/requeue", headers=H)
    assert r.status_code == 409 and "claimed" in r.get_json()["error"]
    assert _result(ext, JID, "cancelled").get_json()["status"] == "held_up"
    for k in ("status", "held_step", "requested_at"):
        assert _row(demo)[k] == before[k]
    assert _claim(ext, run_id=run["id"], requested_at=stamp).status_code == 409


def test_timeout_report_refines_the_reason_but_keeps_the_lock(ext, demo):
    run = _ready_run(demo, ext)
    stamp = _row(demo)["requested_at"]
    assert _claim(ext, run_id=run["id"], requested_at=stamp).status_code == 200
    msg = "Submit was pressed once; no confirmation arrived"
    r = _result(ext, JID, "held_up", error=msg, step="submit-unconfirmed", requested_at=stamp)
    assert r.status_code == 200 and r.get_json()["status"] == "held_up"
    row = _row(demo)
    assert row["last_error"] == msg and row["held_step"] == "submit-unconfirmed"
    # another step never overwrites the lock
    _result(ext, JID, "held_up", error="other", step="package-save", requested_at=stamp)
    row = _row(demo)
    assert row["last_error"] == msg and row["held_step"] == "submit-unconfirmed"
    assert _claim(ext, run_id=run["id"], requested_at=stamp).status_code == 409
    # a retry report cannot put it back
    _result(ext, JID, "failed", error="x")
    assert _row(demo)["status"] == "held_up"


def test_profile_read_for_the_extension_carries_every_form_field(ext):
    from jobarr import profile
    p = ext.get("/api/profile", headers=EXT_HEADERS).get_json()["profile"]
    assert all(k in p for k in profile.FORM_FIELDS)
    for k in ("current_employer", "salary_expectation", "onsite_ok", "previously_employed", "consent_ack"):
        assert p[k] == ""


# ---------------------------------------------------------------- autopilot settings and daily limit
def test_ping_carries_autopilot_settings(ext, cfg):
    _sql(cfg, "INSERT INTO settings (key, value, updated_at) VALUES ('autopilot_submit_when_ready','hidden','x')")
    _sql(cfg, "INSERT INTO settings (key, value, updated_at) VALUES ('autopilot_daily_limit','7','x')")
    assert ext.get("/api/ext/ping", headers=H).get_json()["autopilot_settings"] == {
        "submit_when_ready": "hidden", "daily_limit": 7}


def _set_limit(cfg, n):
    _sql(cfg, "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('autopilot_daily_limit',?,'x')", str(n))


def _applied_elsewhere(cfg, job_id, ago_hours):
    from datetime import datetime, timedelta, timezone
    t = (datetime.now(timezone.utc) - timedelta(hours=ago_hours)).isoformat(timespec="seconds")
    _sql(cfg, "INSERT INTO autopilot (source, job_id, requested_at, status, updated_at)"
              " VALUES ('demo',?,?,'applied',?)", job_id, t, t)


def test_queue_withholds_next_at_the_daily_limit(ext, demo):
    _ready_run(demo, ext)
    assert _queue(ext)["limit"] == {"applied_24h": 0, "max": 25, "reached": False}
    assert _queue(ext)["next"] is not None
    _set_limit(demo, 2)
    _applied_elsewhere(demo, "old1", 30)  # outside the window: not counted
    _applied_elsewhere(demo, "a1", 1)
    d = _queue(ext)
    assert d["limit"] == {"applied_24h": 1, "max": 2, "reached": False} and d["next"] is not None
    _applied_elsewhere(demo, "a2", 2)
    d = _queue(ext)
    assert d["limit"] == {"applied_24h": 2, "max": 2, "reached": True}
    assert d["next"] is None


def test_claim_refused_at_the_daily_limit(ext, demo):
    run = _ready_run(demo, ext)
    stamp = _row(demo)["requested_at"]
    _set_limit(demo, 1)
    _applied_elsewhere(demo, "a1", 1)
    r = _claim(ext, run_id=run["id"], requested_at=stamp)
    assert r.status_code == 409 and "limit" in r.get_json()["error"].lower()
    assert _row(demo)["status"] == "pending"


# ---------------------------------------------------------------- POST .../queue/<id>/progress
def _progress(c, job_id=JID, **body):
    return c.post(f"/api/ext/demo/queue/{job_id}/progress", headers=H, json=body)


def test_progress_is_stored_and_replaced(ext, demo):
    _ready_run(demo, ext)
    r = _progress(ext, step="fill", detail="Filled 3 of 19 fields")
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    row = _row(demo)
    assert (row["progress_step"], row["progress_detail"]) == ("fill", "Filled 3 of 19 fields")
    assert row["progress_at"]
    assert _progress(ext, step="check", detail="").status_code == 200
    assert _row(demo)["progress_step"] == "check"
    assert _progress(ext, step="open").status_code == 200  # detail is optional


def test_progress_validation_and_unknown_job(ext, demo):
    _ready_run(demo, ext)
    for body in ({}, {"step": ""}, {"step": 1}, {"step": "x" * 41}, {"step": "a", "detail": 5},
                 {"step": "a", "detail": "y" * 201}):
        assert _progress(ext, **body).status_code == 400, body
    assert _progress(ext, step="x" * 40, detail="y" * 200).status_code == 200
    assert _progress(ext, "999999", step="fill").status_code == 404
    assert ext.post(f"/api/ext/demo/queue/{JID}/progress", headers=H, data="nope").status_code == 400


def test_progress_only_while_pending_or_claimed(ext, demo):
    run = _ready_run(demo, ext)
    stamp = _row(demo)["requested_at"]
    assert _claim(ext, run_id=run["id"], requested_at=stamp).status_code == 200
    assert _progress(ext, step="submit", detail="Submitting").status_code == 200  # claimed
    _sql(demo, "UPDATE autopilot SET status='held_up', held_step='package-save'")
    assert _progress(ext, step="fill").status_code == 409
    _sql(demo, "UPDATE autopilot SET status='applied'")
    assert _progress(ext, step="fill").status_code == 409


def test_progress_cleared_on_applied_held_cancelled(ext, demo):
    for i, (result, extra) in enumerate((("applied", {}), ("held_up", {"error": "x", "step": "fill"}),
                                         ("cancelled", {}))):
        if i:
            _sql(demo, "DELETE FROM autopilot")
        _ready_run(demo, ext)
        assert _progress(ext, step="fill", detail="d").status_code == 200
        assert _result(ext, JID, result, **extra).status_code == 200
        row = _row(demo)
        assert (row["progress_step"], row["progress_detail"], row["progress_at"]) == (None,) * 3, result
