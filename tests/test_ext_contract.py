"""The extension API contract (jobarr/ext_contract.py), driven end to end through the demo
adapter the way an extension uses it: ping, send, queue, claim, progress, report. Every reply
is checked against its shape, so a change that breaks an extension fails here first."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from jobarr import autopilot, ext_contract, freetext, runs
from tests.conftest import DEMO_JOB, EXT_HEADERS, ready_demo_run, send_job

H = EXT_HEADERS
JID = DEMO_JOB["job_id"]
ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs/plugins.md").read_text()


def _ok(name, r, status=200):
    assert r.status_code == status, r.get_json()
    body = r.get_json()
    assert ext_contract.problems(name, body) == [], body
    return body


def _row(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return autopilot.get_row(conn, "demo", JID)
    finally:
        conn.close()


def test_ping_names_the_contract(ext):
    body = _ok("ping", ext.get("/api/ext/ping", headers=H))
    assert body["api"] == ext_contract.API == 1
    assert body["features"] == list(ext_contract.FEATURES)
    assert body["sources"] == ["demo"]
    assert body["autopilot_settings"] == {"submit_when_ready": "visible", "daily_limit": 25}


def test_the_whole_apply_flow_keeps_the_contract(ext, demo):
    """What a well-behaved extension does for one job, in order."""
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
    assert _ok("queue", ext.get("/api/ext/demo/queue", headers=H))["next"] is None
    _ok("progress", ext.post(f"/api/ext/demo/queue/{JID}/progress", headers=H,
                             json={"step": "submit", "detail": ""}))
    # the site confirmed: report it
    rep = _ok("report", ext.post(f"/api/ext/demo/queue/{JID}", headers=H,
                                 json={"result": "applied", "requested_at": nxt["requested_at"]}))
    assert rep["status"] == "applied"
    # after applied, progress is refused: the job is done
    _ok("error", ext.post(f"/api/ext/demo/queue/{JID}/progress", headers=H,
                          json={"step": "fill", "detail": ""}), 409)


def test_an_unconfirmed_submit_is_held_never_retried(ext, demo):
    run = ready_demo_run(demo, ext)
    stamp = _row(demo)["requested_at"]
    _ok("claim", ext.post(f"/api/ext/demo/queue/{JID}/claim", headers=H,
                          json={"run_id": run["id"], "requested_at": stamp}))
    # no confirmation came: the extension says so, and the claim lock stays
    _ok("report", ext.post(f"/api/ext/demo/queue/{JID}", headers=H, json={
        "result": "held_up", "step": "submit-unconfirmed", "requested_at": stamp,
        "error": "No confirmation after Submit"}))
    row = _row(demo)
    assert row["status"] == "held_up" and row["held_step"] == autopilot.SUBMIT_LOCK_STEP
    # a retry report or a requeue cannot put it back
    ext.post(f"/api/ext/demo/queue/{JID}", headers=H, json={"result": "failed", "error": "x"})
    assert _row(demo)["status"] == "held_up"
    assert _ok("queue", ext.get("/api/ext/demo/queue", headers=H))["next"] is None


def test_a_held_report_lists_the_open_questions(ext, demo):
    ready_demo_run(demo, ext)
    qs = [{"question": "Notice period?", "type": "select", "options": ["None", "1 month"]}]
    _ok("report", ext.post(f"/api/ext/demo/queue/{JID}", headers=H, json={
        "result": "held_up", "step": "fill", "error": "A question needs you", "questions": qs}))
    assert autopilot.held_questions(_row(demo)) == qs
    q = _ok("queue", ext.get("/api/ext/demo/queue", headers=H))
    assert [i["job_id"] for i in q["held_up"]] == [JID]
    bad = ext.post(f"/api/ext/demo/queue/{JID}", headers=H,
                   json={"result": "held_up", "questions": [{"question": "x", "type": "nope"}]})
    _ok("error", bad, 400)


def test_errors_keep_the_contract(ext, client_with_demo):
    _ok("error", client_with_demo.get("/api/ext/ping"), 401)  # no key
    _ok("error", ext.get("/api/ext/nosuch/queue", headers=H), 503)
    _ok("error", ext.post("/api/ext/demo/postings", headers=H, json={"job_id": "1"}), 400)


def test_problems_finds_missing_and_wrong_fields():
    assert ext_contract.problems("claim", {"ok": True, "source": "demo", "job_id": "1",
                                           "run_id": 3, "extra": "fine"}) == []
    got = ext_contract.problems("claim", {"ok": True, "source": "demo", "run_id": True})
    assert "claim.job_id: missing" in got and "claim.run_id: expected int" in got
    assert ext_contract.problems("queue", {"ok": True, "next": None, "waiting": [{}],
                                           "needs_answers": [], "held_up": [], "stopped": [],
                                           "limit": {"applied_24h": 0, "max": 1,
                                                     "reached": False}})
    assert ext_contract.problems("answers", {"ok": True, "answers": "no"}) == [
        "answers.answers: expected a list"]


def test_the_contract_constants():
    assert ext_contract.PROGRESS_STEPS == ("open", "answers", "fill", "check", "submit")
    assert ext_contract.STUCK_AFTER_S == 90
    assert set(ext_contract.WAITING_STATES) == set(autopilot.WAITING_STATES)
    assert autopilot.MAX_PROGRESS_STEP >= max(map(len, ext_contract.PROGRESS_STEPS))
    got = json.loads(json.dumps(ext_contract.as_json()))
    assert got["progress_steps"] == list(ext_contract.PROGRESS_STEPS) and got["stuck_after_s"] == 90


def test_the_contract_prints_as_json():
    out = subprocess.run([sys.executable, "-m", "jobarr.ext_contract"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    assert data["api"] == ext_contract.API and set(data["replies"]) == set(ext_contract.SHAPES)


def test_doc_describes_the_contract():
    m = re.search(r"^## The extension API contract\n(.*?)(?=^## |\Z)", DOC, re.S | re.M)
    assert m, "docs/plugins.md has no contract section"
    section = m.group(1)
    for name in ext_contract.FEATURES:
        assert f"`{name}`" in section, name
    for name in ext_contract.SHAPES:
        assert f"`{name}`" in section, name
    assert "python -m jobarr.ext_contract" in section


def test_the_extension_skeleton_checks_the_same_version():
    js = (ROOT / "examples/extension-demo/jobarr.js").read_text()
    assert re.search(rf"EXPECTED_API\s*=\s*{ext_contract.API}\b", js)
    needed = re.search(r"NEEDED_FEATURES\s*=\s*\[([^\]]*)\]", js).group(1)
    for f in re.findall(r'"([a-z_]+)"', needed):
        assert f in ext_contract.FEATURES, f


@pytest.mark.parametrize("name", sorted(ext_contract.SHAPES))
def test_every_shape_is_well_formed(name):
    def walk(shape):
        if isinstance(shape, list):
            assert len(shape) == 1
            walk(shape[0])
        elif isinstance(shape, dict):
            for v in shape.values():
                walk(v)
        else:
            assert shape.rstrip("?") in ext_contract._TYPES, shape
    walk(ext_contract.SHAPES[name])
