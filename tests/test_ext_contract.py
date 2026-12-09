"""The extension API contract (jobarr/ext_contract.py), driven end to end through the demo
adapter the way an extension uses it: ping, send, queue, claim, progress, report. Every reply
is checked against its shape, so a change that breaks an extension fails here first."""

from __future__ import annotations

from jobarr import autopilot, ext_contract, freetext
from tests.conftest import DEMO_JOB, EXT_HEADERS, ready_demo_run, send_job

H = EXT_HEADERS
JID = DEMO_JOB["job_id"]


def _ok(name, r, status=200):
    assert r.status_code == status, r.get_json()
    body = r.get_json()
    assert ext_contract.problems(name, body) == [], body
    return body


def test_the_whole_apply_flow_keeps_the_contract(ext, demo):
    """What a well-behaved extension does for one job, in order."""
    _ok("ping", ext.get("/api/ext/ping", headers=H))
    assert set(ext_contract.WAITING_STATES) == set(autopilot.WAITING_STATES)
    posted = _ok("postings", send_job(ext))
    assert posted["job_id"] == JID and posted["requested_at"]
    # not tailored yet: nothing to apply
    q = _ok("queue", ext.get("/api/ext/demo/queue", headers=H))
    assert q["next"] is None and [i["job_id"] for i in q["waiting"]] == [JID]
    assert [i["state"] for i in q["waiting"]] == ["tailoring"]
    assert q["waiting"][0]["state"] in ext_contract.WAITING_STATES
    # the run finishes; the queue offers the job with the run to claim
    run = ready_demo_run(demo, ext)
    freetext.save(demo.runs.runs_dir, run["id"], [
        {"question": "Why us?", "answer": "Because.", "needs_user": False, "edited": False}])
    q = _ok("queue", ext.get("/api/ext/demo/queue", headers=H))
    nxt = q["next"]
    assert nxt["job_id"] == JID and nxt["run_id"] == run["id"] and nxt["url"] == DEMO_JOB["url"]
    assert q["limit"] == {"applied_24h": 0, "max": 25, "reached": False}
    jobs = _ok("jobs", ext.get(f"/api/ext/demo/jobs?ids={JID}", headers=H))
    assert ext_contract.problems("postings", {**posted, "state": jobs["jobs"][JID]}) == []
    _ok("ready", ext.get("/api/ext/demo/ready", headers=H))
    answers = _ok("answers", ext.get(f"/api/ext/demo/answers/{JID}", headers=H))
    assert answers["answers"] == [{"question": "Why us?", "answer": "Because."}]
    # filling: progress is accepted while the job is pending
    _ok("progress", ext.post(f"/api/ext/demo/queue/{JID}/progress", headers=H,
                             json={"step": "fill", "detail": "Filling 3 fields"}))
    # just before Submit: the claim, once
    claim = {"run_id": nxt["run_id"], "requested_at": nxt["requested_at"]}
    _ok("claim", ext.post(f"/api/ext/demo/queue/{JID}/claim", headers=H, json=claim))
    again = ext.post(f"/api/ext/demo/queue/{JID}/claim", headers=H, json=claim)
    _ok("error", again, 409)
    q = _ok("queue", ext.get("/api/ext/demo/queue", headers=H))
    assert q["next"] is None and [i["job_id"] for i in q["held_up"]] == [JID]
    _ok("progress", ext.post(f"/api/ext/demo/queue/{JID}/progress", headers=H,
                             json={"step": "submit", "detail": ""}))
    # the site confirmed: report it
    rep = _ok("report", ext.post(f"/api/ext/demo/queue/{JID}", headers=H,
                                 json={"result": "applied", "requested_at": nxt["requested_at"]}))
    assert rep["status"] == "applied"
    # after applied, progress is refused: the job is done
    _ok("error", ext.post(f"/api/ext/demo/queue/{JID}/progress", headers=H,
                          json={"step": "fill", "detail": ""}), 409)


def test_errors_keep_the_contract(ext, client_with_demo):
    _ok("error", client_with_demo.get("/api/ext/ping"), 401)  # no key
    _ok("error", ext.get("/api/ext/nosuch/queue", headers=H), 503)
    _ok("error", ext.post("/api/ext/demo/postings", headers=H, json={"job_id": "1"}), 400)


