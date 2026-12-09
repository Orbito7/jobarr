"""The autopilot queue as a core module, keyed by (source, job_id). Module-level behaviour,
on the demo source; the route-driven tests are in test_api_extension.py (demo) and in
each adapter's own tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jobarr import plugins, db, runs
from jobarr.plugin_api import import_autopilot_rows
from jobarr.autopilot import (
    UNMARKED_REASON, attention, get_row, needs_answers, queue_state, queue_view, queued,
    claim, release_applied, request_apply, requeue, rows, set_applied, set_cancelled, set_failed,
    set_held_up, stale, statuses,
)
from tests.conftest import insert_job, switch_plugin, with_adapter
from tests.test_api_runs import _write_snapshot

SRC = "demo"
JID = "100"


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


def _job(cfg, job_id=JID, source=SRC, company="acme", title="Data Intern"):
    insert_job(cfg, ats=source, company=company, company_name="Acme Corp", job_id=job_id,
               title=title, url=f"http://x/{job_id}",
               raw=json.dumps({source: {"ref": f"REF-{job_id}"}}))


_seq = iter(range(1, 10**6))


def _run(cfg, conn, status="done", job_id=JID, source=SRC, company="acme", fit=None,
         pdfs=True, **snap):
    """A run for the job, left in `status`; a done run gets a valid snapshot (+ PDFs)."""
    rid = runs.create_run(conn, kind="apply", inbox_relpath=f"jobs/inbox/{source}-{job_id}-{next(_seq)}.md",
                          company="Acme", title="Data Intern",
                          job={"ats": source, "company": company, "job_id": job_id})
    if status != "queued":
        runs.finish_run(conn, rid, status, fit=fit if fit is not None else (7 if status == "done" else None))
    run = runs.get_run(conn, rid)
    if status == "done":
        _write_snapshot(cfg, run, **snap)
        if pdfs:
            out = Path(cfg.repo_path) / run["out_folder"]
            out.mkdir(parents=True, exist_ok=True)
            (out / "R.pdf").write_bytes(b"%PDF")
            (out / "C.pdf").write_bytes(b"%PDF")
    return run


def _sent(cfg, conn, status="done", job_id=JID, source=SRC, **kw):
    """A job Sent to autopilot: stored, a run in `status`, and a pending row."""
    _job(cfg, job_id=job_id, source=source)
    run = _run(cfg, conn, status, job_id=job_id, source=source, **kw)
    request_apply(conn, source, job_id)
    return run


def _ready(cfg, conn, job_id=JID, source=SRC, **snap):
    return _sent(cfg, conn, "done", job_id=job_id, source=source, **snap)


def _user(cfg, value, job_id=JID, source=SRC):
    w = db.write_conn(cfg.db_path)
    try:
        w.execute("UPDATE jobs SET user_status=? WHERE ats=? AND job_id=?", (value, source, job_id))
        w.commit()
    finally:
        w.close()


def _set_row(conn, job_id=JID, source=SRC, **cols):
    sets = ",".join(f"{k}=?" for k in cols)
    conn.execute(f"UPDATE autopilot SET {sets} WHERE source=? AND job_id=?",
                 [*cols.values(), source, job_id])


def _retry_now(conn):
    conn.execute("UPDATE autopilot SET retry_at='2000-01-01T00:00:00+00:00'")


def _q(cfg, conn, source=SRC, **kw):
    return queue_view(cfg, conn, source, **kw)


def _next_id(cfg, conn, **kw):
    n = _q(cfg, conn, **kw)["next"]
    return n["job_id"] if n else None


# ------------------------------------------------------------------ ported queue behaviour
def test_ready_without_questions_is_next(cfg, conn):
    _ready(cfg, conn)
    d = _q(cfg, conn)
    assert d["next"]["posting_id"] == JID
    assert d["next"]["title"] and d["next"]["organization"]
    assert d["waiting"] == [] and d["needs_answers"] == []


def test_next_is_oldest_pending(cfg, conn):
    _ready(cfg, conn, "100")
    _ready(cfg, conn, "101")
    _set_row(conn, "101", requested_at="2000-01-01T00:00:00+00:00")
    assert _next_id(cfg, conn) == "101"


def test_open_questions_wait_until_answered(cfg, conn):
    run = _ready(cfg, conn, questions=["Which project?"])
    d = _q(cfg, conn)
    assert d["next"] is None
    item = d["needs_answers"][0]
    assert d["needs_answers"] == [{"source": SRC, "job_id": JID, "posting_id": JID,
                                   "company": "acme", "ref": None,
                                   "title": item["title"], "organization": item["organization"],
                                   "requested_at": get_row(conn, SRC, JID)["requested_at"],
                                   "run_id": run["id"], "label": "Ready · needs answers",
                                   "reason": "answer questions"}]
    # answering makes a revise run: tailoring, still not next
    revise = _run(cfg, conn, "queued")
    d = _q(cfg, conn)
    assert d["next"] is None and d["needs_answers"] == []
    assert [w["posting_id"] for w in d["waiting"]] == [JID]
    # the revise is ready with no open questions: applied automatically
    runs.finish_run(conn, revise["id"], "done")
    _write_snapshot(cfg, revise)
    out = Path(cfg.repo_path) / revise["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "R.pdf").write_bytes(b"%PDF")
    (out / "C.pdf").write_bytes(b"%PDF")
    assert _next_id(cfg, conn) == JID


def test_skipped_never_applied(cfg, conn):
    _sent(cfg, conn, "skipped")
    d = _q(cfg, conn)
    assert {k: d[k] for k in ("next", "waiting", "needs_answers")} == {
        "next": None, "waiting": [], "needs_answers": []}
    assert [s["posting_id"] for s in d["stopped"]] == [JID]


def test_applied_marks_job_and_leaves_queue(cfg, conn):
    _ready(cfg, conn)
    set_applied(conn, SRC, JID)
    assert get_row(conn, SRC, JID)["status"] == "applied"
    assert _q(cfg, conn)["next"] is None
    # a later Send doesn't make it pending again
    request_apply(conn, SRC, JID)
    assert get_row(conn, SRC, JID)["status"] == "applied" and _q(cfg, conn)["next"] is None


def test_job_marked_applied_elsewhere_is_not_next(cfg, conn):
    _ready(cfg, conn)
    _user(cfg, "applied")
    assert _q(cfg, conn)["next"] is None


def test_failed_stays_pending_with_retry_delay(cfg, conn):
    _ready(cfg, conn)
    assert set_failed(conn, SRC, JID, "Couldn't find your saved search.") is True
    row = get_row(conn, SRC, JID)
    assert row["status"] == "pending" and row["last_error"].startswith("Couldn't find")
    assert row["retry_at"]
    # not offered again inside the 30 minutes, so autopilot can't loop on it
    assert _q(cfg, conn)["next"] is None
    assert datetime.fromisoformat(row["retry_at"]) - datetime.fromisoformat(row["updated_at"]) \
        == timedelta(minutes=30)
    _retry_now(conn)
    assert _next_id(cfg, conn) == JID


def test_cancelled_leaves_queue_until_sent_again(cfg, conn):
    _ready(cfg, conn)
    assert set_cancelled(conn, SRC, JID) is True
    assert get_row(conn, SRC, JID)["status"] == "cancelled"
    assert _q(cfg, conn)["next"] is None
    request_apply(conn, SRC, JID)
    assert get_row(conn, SRC, JID)["status"] == "pending"
    assert _next_id(cfg, conn) == JID


def test_failed_after_cancel_stays_cancelled(cfg, conn):
    _ready(cfg, conn)
    set_cancelled(conn, SRC, JID)
    assert set_failed(conn, SRC, JID, "x") is False
    assert get_row(conn, SRC, JID)["status"] == "cancelled"


def test_runs_list_shows_needs_answers(cfg, conn):
    run = _ready(cfg, conn)
    assert needs_answers(cfg, conn) == []
    _write_snapshot(cfg, run, questions=["Which project?"])
    na = needs_answers(cfg, conn)
    assert [(n["posting_id"], n["run_id"]) for n in na] == [(JID, run["id"])]


def test_handed_off_never_retries_until_sent_again(cfg, conn):
    _ready(cfg, conn)
    assert set_held_up(conn, SRC, JID, "Couldn't tell which package to use", None) is True
    assert get_row(conn, SRC, JID)["status"] == "held_up"
    _retry_now(conn)
    assert _q(cfg, conn)["next"] is None
    assert get_row(conn, SRC, JID)["last_error"].startswith("Couldn't tell")
    # a later automatic "failed" can't put it back in the queue
    set_failed(conn, SRC, JID, "x")
    assert get_row(conn, SRC, JID)["status"] == "held_up"
    request_apply(conn, SRC, JID)
    assert get_row(conn, SRC, JID)["status"] == "pending"
    assert _next_id(cfg, conn) == JID


def test_two_failed_attempts_stop_retries(cfg, conn):
    _ready(cfg, conn)
    set_failed(conn, SRC, JID, "a")
    assert get_row(conn, SRC, JID)["status"] == "pending"
    _retry_now(conn)
    assert _next_id(cfg, conn) == JID
    set_failed(conn, SRC, JID, "b")
    assert get_row(conn, SRC, JID)["status"] == "failed"
    _retry_now(conn)
    assert _q(cfg, conn)["next"] is None
    row = get_row(conn, SRC, JID)
    assert row["attempts"] == 2 and row["last_error"] == "b"
    request_apply(conn, SRC, JID)
    assert get_row(conn, SRC, JID)["attempts"] == 0 and _next_id(cfg, conn) == JID


def test_final_failure_stops_at_once(cfg, conn):
    _ready(cfg, conn)
    # after the package was saved the user may finish by hand: held up, never retried
    assert set_failed(conn, SRC, JID, "Posting isn't in your results.", final=True) is True
    assert get_row(conn, SRC, JID)["status"] == "held_up"
    _retry_now(conn)
    assert _q(cfg, conn)["next"] is None


def test_cancel_and_handoff_without_a_job_are_ignored(cfg, conn):
    assert set_cancelled(conn, SRC, "777777") is False
    assert set_held_up(conn, SRC, "777777", "x", None) is False
    assert set_failed(conn, SRC, "777777", "x") is False
    assert get_row(conn, SRC, "777777") is None


def test_cancel_withdraws_from_any_status_but_applied(cfg, conn):
    _ready(cfg, conn)
    set_held_up(conn, SRC, JID, "x", None)
    assert set_cancelled(conn, SRC, JID) is True
    assert get_row(conn, SRC, JID)["status"] == "cancelled"
    set_applied(conn, SRC, JID)
    assert set_cancelled(conn, SRC, JID) is False
    assert get_row(conn, SRC, JID)["status"] == "applied"


def test_ignored_job_is_not_next(cfg, conn):
    _ready(cfg, conn)
    _user(cfg, "ignored")
    assert _q(cfg, conn)["next"] is None


def test_runs_list_shows_autopilot_attention(cfg, conn):
    run = _sent(cfg, conn, "failed")
    att = attention(cfg, conn)
    assert [(a["posting_id"], a["status"]) for a in att] == [(JID, "tailor_failed")]
    set_held_up(conn, SRC, JID, "press Submit Application yourself", None)
    att = attention(cfg, conn)
    assert [(a["posting_id"], a["status"], a["last_error"]) for a in att] == [
        (JID, "held_up", "press Submit Application yourself")]
    assert att[0]["run_id"] == run["id"]


def test_send_returns_requested_at_and_queue_carries_it(cfg, conn):
    _job(cfg)
    _run(cfg, conn, "queued")
    stamp = request_apply(conn, SRC, JID)
    assert stamp == get_row(conn, SRC, JID)["requested_at"]
    assert _q(cfg, conn)["waiting"][0]["requested_at"] == stamp


def test_stale_withdraw_is_ignored_after_a_new_send(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, requested_at="2026-01-02T00:00:00+00:00")
    row = get_row(conn, SRC, JID)
    assert stale(row, "2026-01-01T00:00:00+00:00") is True
    # the current request's stamp (or none) still withdraws
    assert stale(row, "2026-01-02T00:00:00+00:00") is False
    assert stale(row, None) is False and stale(row, "") is False
    assert stale(None, "2026-01-01T00:00:00+00:00") is False


def test_queue_skip_offers_the_next_eligible_posting(cfg, conn):
    _ready(cfg, conn, "100")
    _ready(cfg, conn, "101")
    _set_row(conn, "100", requested_at="2000-01-01T00:00:00+00:00")
    assert _next_id(cfg, conn) == "100"
    assert _next_id(cfg, conn, skip=frozenset({"100", "999"})) == "101"
    assert _q(cfg, conn, skip=frozenset({"100", "101"}))["next"] is None


def test_cancel_with_the_newest_send_stamp_withdraws(cfg, conn):
    # begin@10:00, Send@10:05 (the row's request now), then a cancel stamped 10:05
    _ready(cfg, conn)
    _set_row(conn, requested_at="2026-10-28T10:05:00+00:00")
    row = get_row(conn, SRC, JID)
    assert stale(row, "2026-10-28T10:00:00+00:00") is True
    assert stale(row, "2026-10-28T10:05:00+00:00") is False


def test_autopilot_stopped_drops_jobs_marked_applied(cfg, conn):
    _sent(cfg, conn, "failed")
    set_held_up(conn, SRC, JID, "x", None)
    assert len(attention(cfg, conn)) == 1
    _user(cfg, "applied")
    assert attention(cfg, conn) == []


def test_needs_answers_only_lists_jobs_autopilot_is_waiting_on(cfg, conn):
    _ready(cfg, conn, questions=["Which project?"])
    assert len(needs_answers(cfg, conn)) == 1
    # marked applied (or ignored) by hand: done with it
    _user(cfg, "applied")
    assert needs_answers(cfg, conn) == []
    _user(cfg, "")
    # autopilot stopped: it isn't waiting on answers any more
    set_cancelled(conn, SRC, JID)
    assert needs_answers(cfg, conn) == []


def test_queued_lists_queued_tailoring_and_retry_wait_oldest_first(cfg, conn):
    assert queued(cfg, conn) == []
    _sent(cfg, conn, "queued", job_id="j1")          # still tailoring
    _ready(cfg, conn, job_id="j2")                   # ready and queued
    _ready(cfg, conn, job_id="j3")                   # ready, waiting out a retry delay
    later = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
    _set_row(conn, job_id="j3", retry_at=later)
    for i, j in enumerate(("j1", "j2", "j3")):       # requested oldest first: j1, j2, j3
        _set_row(conn, job_id=j, requested_at=f"2026-01-0{i + 1}T00:00:00+00:00")
    got = queued(cfg, conn)
    assert [(q["job_id"], q["state"]) for q in got] == [
        ("j1", "tailoring"), ("j2", "queued"), ("j3", "retry_wait")]
    assert got[0]["label"] == "Tailoring" and got[1]["label"] == "Ready · queued"
    assert got[2]["label"].startswith("Ready · retry in ") and got[2]["retry_at"] == later
    q0 = got[0]
    assert {"source", "job_id", "posting_id", "company", "ref", "run_id", "title",
            "organization", "state", "label", "retry_at", "url"} <= set(q0)
    assert q0["title"] == "Data Intern" and q0["run_id"] is not None
    assert queued(cfg, conn, limit=2) == got[:2]


def test_queued_leaves_out_everything_else(cfg, conn):
    _ready(cfg, conn, job_id="needs", questions=["Which project?"])
    _ready(cfg, conn, job_id="warn", warnings=["R.pdf: 2 pages"])
    _sent(cfg, conn, "skipped", job_id="low", fit=3)
    _sent(cfg, conn, "failed", job_id="tf")
    _ready(cfg, conn, job_id="held")
    set_held_up(conn, SRC, "held", "press Submit yourself", None)
    _ready(cfg, conn, job_id="cancelled")
    set_cancelled(conn, SRC, "cancelled")
    _ready(cfg, conn, job_id="applied")
    set_applied(conn, SRC, "applied")
    _ready(cfg, conn, job_id="user-applied")
    _user(cfg, "applied", job_id="user-applied")
    _ready(cfg, conn, job_id="ignored")
    _user(cfg, "ignored", job_id="ignored")
    _ready(cfg, conn, job_id="ok")
    assert [q["job_id"] for q in queued(cfg, conn)] == ["ok"]


# ------------------------------------------------------------------ queue_state labels
def _qs(cfg, conn, job_id=JID, now=None):
    return queue_state(cfg, conn, SRC, job_id, now=now)


def _st_applied_row(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="applied")


def _st_applied_user(cfg, conn):
    _ready(cfg, conn)
    _user(cfg, "applied")


def _st_ignored(cfg, conn):
    _ready(cfg, conn)
    _user(cfg, "ignored")


def _st_held_up(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="held_up", last_error="press Submit yourself")


def _st_failed(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="failed", last_error="no saved search")


def _st_cancelled(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="cancelled")


def _st_tailoring(cfg, conn):
    _sent(cfg, conn, "queued")


def _st_low_fit(cfg, conn):
    _sent(cfg, conn, "skipped", fit=3)


def _st_tailor_failed(cfg, conn):
    _sent(cfg, conn, "failed")


def _st_needs_answers(cfg, conn):
    _ready(cfg, conn, questions=["Which project?"])


def _st_needs_check(cfg, conn):
    _ready(cfg, conn, warnings=["R.pdf: 2 pages"])


def _st_retry_wait(cfg, conn):
    _ready(cfg, conn)
    later = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
    _set_row(conn, retry_at=later)


def _st_queued(cfg, conn):
    _ready(cfg, conn)


def _st_not_sent(cfg, conn):
    _sent(cfg, conn, "queued")
    conn.execute("DELETE FROM runs")


@pytest.mark.parametrize("setup,state,label", [
    (_st_applied_row, "applied", "Applied"),
    (_st_applied_user, "applied", "Applied"),
    (_st_ignored, "ignored", "Ignored"),
    (_st_held_up, "held_up", "Held up: press Submit yourself"),
    (_st_failed, "stopped", "Stopped: no saved search"),
    (_st_cancelled, "stopped", "Stopped: cancelled"),
    (_st_tailoring, "tailoring", "Tailoring"),
    (_st_low_fit, "low_fit", "Skipped · low fit 3/10"),
    (_st_tailor_failed, "tailor_failed", "Tailoring failed"),
    (_st_needs_answers, "needs_answers", "Ready · needs answers"),
    (_st_needs_check, "held_up", "Held up: Check found problems"),
    (_st_retry_wait, "retry_wait", "Ready · retry in 30 min"),
    (_st_queued, "queued", "Ready · queued"),
    (_st_not_sent, "not_sent", "Not tailored yet"),
])
def test_queue_state_every_state(cfg, conn, setup, state, label):
    setup(cfg, conn)
    qs = _qs(cfg, conn)
    assert (qs["state"], qs["label"]) == (state, label)
    assert set(qs) == {"state", "label", "reason", "run_id", "fit", "retry_at"}


def test_queue_state_none_without_a_row(cfg, conn):
    assert _qs(cfg, conn, "999999") is None


def test_low_fit_pending_listed_in_attention(cfg, conn):
    run = _sent(cfg, conn, "skipped", fit=3)
    att = attention(cfg, conn)
    assert [(a["posting_id"], a["status"], a["label"], a["last_error"], a["fit"]) for a in att] == [
        (JID, "low_fit", "Skipped · low fit 3/10", "Skipped · low fit 3/10", 3)]
    assert att[0]["run_id"] == run["id"]


def test_low_fit_not_offered_as_next(cfg, conn):
    run = _sent(cfg, conn, "skipped", fit=3)
    d = _q(cfg, conn)
    assert d["next"] is None
    assert [(s["posting_id"], s["label"], s["run_id"]) for s in d["stopped"]] == [
        (JID, "Skipped · low fit 3/10", run["id"])]
    assert d["stopped"][0]["title"] and d["stopped"][0]["organization"]


def test_low_fit_then_rerun_is_queued(cfg, conn):
    _sent(cfg, conn, "skipped", fit=3)
    _run(cfg, conn, "done")  # "Tailor anyway" ran and finished
    assert _qs(cfg, conn)["state"] == "queued"
    d = _q(cfg, conn)
    assert d["next"]["posting_id"] == JID and d["next"]["label"] == "Ready · queued"
    assert d["stopped"] == []
    assert attention(cfg, conn) == []


def test_retry_wait_label_minutes(cfg, conn):
    _ready(cfg, conn)
    retry = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    _set_row(conn, retry_at=retry.isoformat(timespec="seconds"))
    qs = _qs(cfg, conn, now=retry - timedelta(minutes=12))
    assert qs["label"] == "Ready · retry in 12 min"
    assert qs["retry_at"] == retry.isoformat(timespec="seconds")


def test_stopped_label_strips_jobhub_prefix(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="held_up", last_error="jobhub: the Apply page didn't open")
    qs = _qs(cfg, conn)
    assert qs["label"] == "Held up: the Apply page didn't open"
    assert qs["reason"] == "the Apply page didn't open"


def test_stopped_label_strips_jobarr_prefix(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="held_up", last_error="Jobarr: the Apply page didn't open")
    assert _qs(cfg, conn)["reason"] == "the Apply page didn't open"


def test_queue_items_carry_labels(cfg, conn):
    run = _ready(cfg, conn)
    assert _q(cfg, conn)["next"]["label"] == "Ready · queued"
    _write_snapshot(cfg, run, questions=["Which project?"])
    assert _q(cfg, conn)["needs_answers"][0]["label"] == "Ready · needs answers"
    _run(cfg, conn, "queued")
    assert _q(cfg, conn)["waiting"][0]["label"] == "Tailoring"


def test_requeue_resets_held_up_row(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="held_up", last_error="x", attempts=2,
             retry_at="2999-01-01T00:00:00+00:00", requested_at="2000-01-01T00:00:00+00:00")
    stamp = requeue(conn, SRC, JID)
    row = get_row(conn, SRC, JID)
    assert stamp == row["requested_at"]
    assert (row["status"], row["attempts"], row["retry_at"], row["last_error"]) == (
        "pending", 0, None, None)
    assert row["requested_at"] > "2000-01-01T00:00:00+00:00"
    assert _next_id(cfg, conn) == JID


def test_requeue_applied_409(cfg, conn):
    _ready(cfg, conn)
    _set_row(conn, status="applied")
    assert requeue(conn, SRC, JID) is None
    assert get_row(conn, SRC, JID)["status"] == "applied"
    assert requeue(conn, SRC, "999999") is None


# ------------------------------------------------------------------ check warnings hold autopilot
def _held(cfg, conn, **snap):
    return _ready(cfg, conn, warnings=["R.pdf: 2 pages"], **snap)


def test_queue_state_needs_check_label(cfg, conn):
    _held(cfg, conn)
    assert _qs(cfg, conn)["label"] == "Held up: Check found problems"
    assert _q(cfg, conn)["next"] is None


def test_questions_win_over_warnings(cfg, conn):
    _held(cfg, conn, questions=["Which project?"])
    assert _qs(cfg, conn)["state"] == "needs_answers"


def test_warnings_job_is_held_up_not_needs_answers(cfg, conn):
    run = _held(cfg, conn)
    d = _q(cfg, conn)
    assert d["needs_answers"] == []
    assert [(n["posting_id"], n["run_id"], n["reason"], n["warnings"]) for n in d["held_up"]] == [
        (JID, run["id"], "Check found problems", True)]


def test_runs_page_lists_warning_hold_as_held_up(cfg, conn):
    run = _held(cfg, conn)
    assert needs_answers(cfg, conn) == []
    assert [(a["posting_id"], a["status"], a["last_error"], a["warnings"], a["run_id"])
            for a in attention(cfg, conn)] == [
        (JID, "held_up", "Check found problems", True, run["id"])]


def test_needs_answers_reason_for_questions(cfg, conn):
    _ready(cfg, conn, questions=["Which project?"])
    assert _q(cfg, conn)["needs_answers"][0]["reason"] == "answer questions"
    assert needs_answers(cfg, conn)[0]["reason"] == "answer questions"


def test_warnings_ok_releases_autopilot(cfg, conn):
    run = _held(cfg, conn)
    _write_snapshot(cfg, run, warnings=["R.pdf: 2 pages"], warnings_ok=True)
    assert _next_id(cfg, conn) == JID


def test_warnings_ok_returns_job_to_next(cfg, conn):
    run = _held(cfg, conn)
    assert _q(cfg, conn)["next"] is None
    _write_snapshot(cfg, run, warnings=["R.pdf: 2 pages"], warnings_ok=True)
    q = _q(cfg, conn)
    assert q["held_up"] == [] and q["next"]["posting_id"] == JID


# ------------------------------------------------------------------ held up
def test_held_up_report_with_step(cfg, conn):
    _ready(cfg, conn)
    assert set_held_up(conn, SRC, JID, "jobhub: the job site wouldn't save the application",
                       "form-save") is True
    row = get_row(conn, SRC, JID)
    assert row["held_step"] == "form-save"
    assert row["last_error"] == "jobhub: the job site wouldn't save the application"
    _retry_now(conn)
    q = _q(cfg, conn)
    assert q["next"] is None
    assert [(h["posting_id"], h["reason"], h["step"], h["warnings"]) for h in q["held_up"]] == [
        (JID, "the job site wouldn't save the application", "form-save", False)]
    assert q["held_up"][0]["label"] == "Held up: the job site wouldn't save the application"


def test_handed_off_maps_to_held_up(cfg, conn):
    _ready(cfg, conn)
    set_held_up(conn, SRC, JID, "x", None)
    row = get_row(conn, SRC, JID)
    assert row["status"] == "held_up" and row["held_step"] is None


def test_new_send_clears_held_step(cfg, conn):
    _ready(cfg, conn)
    set_held_up(conn, SRC, JID, "x", "submit")
    request_apply(conn, SRC, JID)
    row = get_row(conn, SRC, JID)
    assert row["status"] == "pending" and row["held_step"] is None


def test_next_carries_attempts(cfg, conn):
    _ready(cfg, conn)
    assert _q(cfg, conn)["next"]["attempts"] == 0
    set_failed(conn, SRC, JID, "slow")
    _retry_now(conn)
    assert _q(cfg, conn)["next"]["attempts"] == 1


# ------------------------------------------------------------------ un-marking applied releases the row
def test_unmarking_applied_releases_the_autopilot_row(cfg, conn):
    _ready(cfg, conn)
    set_applied(conn, SRC, JID)
    assert release_applied(conn, SRC, JID) is True
    row = get_row(conn, SRC, JID)
    assert row["status"] == "cancelled" and row["last_error"] == UNMARKED_REASON
    # never queued by itself
    assert _q(cfg, conn)["next"] is None
    assert _qs(cfg, conn)["state"] == "stopped"
    # Apply now works again
    assert requeue(conn, SRC, JID) is not None
    assert get_row(conn, SRC, JID)["status"] == "pending"


def test_marking_applied_again_after_an_unmark_shows_applied(cfg, conn):
    _ready(cfg, conn)
    set_applied(conn, SRC, JID)
    release_applied(conn, SRC, JID)
    _user(cfg, "applied")
    assert _qs(cfg, conn)["state"] == "applied"
    assert _q(cfg, conn)["next"] is None


def test_unmarking_a_hand_marked_job_leaves_a_pending_row_alone(cfg, conn):
    _ready(cfg, conn)  # Sent: pending
    assert release_applied(conn, SRC, JID) is False
    row = get_row(conn, SRC, JID)
    assert row["status"] == "pending" and row["last_error"] is None
    assert _next_id(cfg, conn) == JID


def test_unmarking_a_job_autopilot_never_had_adds_no_row(cfg, conn):
    assert release_applied(conn, SRC, "1") is False
    assert get_row(conn, SRC, "1") is None


# ------------------------------------------------------------------ keyed by source (Review Focus 1)
def test_same_job_id_in_two_sources_is_two_rows(conn):
    request_apply(conn, "demo", "100")
    request_apply(conn, "other", "100")
    set_applied(conn, "demo", "100")
    assert get_row(conn, "other", "100")["status"] == "pending"
    assert get_row(conn, "demo", "100")["status"] == "applied"
    assert statuses(conn, "demo") == {"100": "applied"}
    assert statuses(conn, "other") == {"100": "pending"}
    assert set(rows(conn)) == {("demo", "100"), ("other", "100")}


def test_queue_view_only_lists_its_source(cfg, conn):
    _ready(cfg, conn, JID, "demo")
    _ready(cfg, conn, JID, "other")
    _set_row(conn, JID, "other", requested_at="2000-01-01T00:00:00+00:00")
    d = _q(cfg, conn, "demo")
    assert (d["next"]["source"], d["next"]["job_id"]) == ("demo", JID)
    assert _q(cfg, conn, "other")["next"]["source"] == "other"
    # the other source's state never leaks: held up there, still next here
    set_held_up(conn, "other", JID, "x", "submit")
    assert _q(cfg, conn, "demo")["next"]["source"] == "demo"
    assert _q(cfg, conn, "demo")["held_up"] == []
    assert [h["source"] for h in _q(cfg, conn, "other")["held_up"]] == ["other"]
    assert queue_state(cfg, conn, "demo", JID)["state"] == "queued"
    assert queue_state(cfg, conn, "other", JID)["state"] == "held_up"
    assert queue_view(cfg, conn, "nosuch") == {"next": None, "waiting": [], "needs_answers": [],
                                               "held_up": [], "stopped": [],
                                               "limit": {"applied_24h": 0, "max": 25, "reached": False}}


def test_queue_state_uses_its_own_sources_job_and_runs(cfg, conn):
    _ready(cfg, conn, JID, "demo")
    _sent(cfg, conn, "skipped", JID, "other", fit=2)
    _user(cfg, "ignored", JID, "other")
    assert queue_state(cfg, conn, "demo", JID)["state"] == "queued"
    assert queue_state(cfg, conn, "other", JID)["state"] == "ignored"
    assert [(a["source"], a["job_id"]) for a in attention(cfg, conn)] == []
    _user(cfg, "", JID, "other")
    assert [(a["source"], a["status"]) for a in attention(cfg, conn)] == [("other", "low_fit")]


def test_needs_answers_keeps_sources_apart(cfg, conn):
    _ready(cfg, conn, JID, "demo", questions=["Which project?"])
    _ready(cfg, conn, JID, "other", questions=["Which project?"])
    set_cancelled(conn, "other", JID)
    assert [(n["source"], n["job_id"]) for n in needs_answers(cfg, conn)] == [("demo", JID)]


def test_cancel_and_requeue_do_not_cross_sources(conn):
    request_apply(conn, "demo", "100")
    request_apply(conn, "other", "100")
    assert set_cancelled(conn, "demo", "100") is True
    assert get_row(conn, "other", "100")["status"] == "pending"
    set_failed(conn, "other", "100", "a")
    assert requeue(conn, "demo", "100") is not None
    assert get_row(conn, "other", "100")["attempts"] == 1
    set_held_up(conn, "demo", "100", "x", "submit")
    assert get_row(conn, "other", "100")["status"] == "pending"
    set_applied(conn, "other", "100")
    assert release_applied(conn, "demo", "100") is False
    assert release_applied(conn, "other", "100") is True
    assert get_row(conn, "demo", "100")["status"] == "held_up"


def test_a_job_in_another_source_is_not_this_ones(cfg, conn):
    # the row is demo's but only an "other" job with that id is stored: demo has no job
    _job(cfg, JID, "other")
    _run(cfg, conn, "done", JID, "other")
    request_apply(conn, "demo", JID)
    assert _q(cfg, conn, "demo")["next"] is None
    assert queue_state(cfg, conn, "demo", JID)["state"] == "not_sent"


# ------------------------------------------------------------------ import
ROWS = [
    {"posting_id": "100", "requested_at": "2026-01-01T00:00:00+00:00", "status": "held_up",
     "updated_at": "2026-01-02T00:00:00+00:00", "last_error": "press Submit", "retry_at": None,
     "attempts": 1, "held_step": "submit"},
    {"posting_id": "101", "requested_at": "2026-01-03T00:00:00+00:00", "status": "failed",
     "updated_at": "2026-01-04T00:00:00+00:00", "last_error": "b",
     "retry_at": "2026-01-04T00:30:00+00:00", "attempts": 2, "held_step": None},
]


def test_import_rows_is_idempotent(conn):
    assert import_autopilot_rows(conn, "demo", ROWS) == 2 and import_autopilot_rows(conn, "demo", ROWS) == 0


def test_import_rows_keeps_status_attempts_and_step(conn):
    import_autopilot_rows(conn, "demo", ROWS)
    a, b = get_row(conn, "demo", "100"), get_row(conn, "demo", "101")
    assert {k: a[k] for k in ("source", "job_id", "status", "attempts", "held_step", "last_error",
                              "requested_at", "updated_at")} == {
        "source": "demo", "job_id": "100", "status": "held_up", "attempts": 1,
        "held_step": "submit", "last_error": "press Submit",
        "requested_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-02T00:00:00+00:00"}
    assert (b["status"], b["attempts"], b["retry_at"]) == ("failed", 2, "2026-01-04T00:30:00+00:00")


def test_import_rows_never_overwrites_a_queued_row(conn):
    request_apply(conn, "demo", "100")
    assert import_autopilot_rows(conn, "demo", ROWS) == 1
    assert get_row(conn, "demo", "100")["status"] == "pending"
    # another source's rows are its own
    assert import_autopilot_rows(conn, "other", ROWS) == 2


def test_import_rows_old_shape_without_attempts_or_step(conn):
    old = [{"posting_id": "7", "requested_at": "t", "status": "applied", "updated_at": "t",
            "last_error": None, "retry_at": None}]
    assert import_autopilot_rows(conn, "demo", old) == 1
    row = get_row(conn, "demo", "7")
    assert (row["status"], row["attempts"], row["held_step"]) == ("applied", 0, None)


# ------------------------------------------------------------------ item shape
def test_items_carry_job_id_and_posting_id(cfg, conn):
    _ready(cfg, conn)
    item = _q(cfg, conn)["next"]
    assert item["job_id"] == item["posting_id"] == "100"
    assert (item["source"], item["company"], item["ref"]) == ("demo", "acme", None)


def test_items_carry_the_adapters_ref_with_a_registry(cfg, conn, demo):
    reg = plugins.load(demo)
    _ready(cfg, conn, questions=["Which project?"])
    na = _q(cfg, conn, registry=reg)["needs_answers"][0]
    assert na["ref"] == "REF-100"
    assert needs_answers(cfg, conn, registry=reg)[0]["ref"] == "REF-100"
    set_held_up(conn, SRC, JID, "x", None)
    att = attention(cfg, conn, registry=reg)[0]
    assert (att["ref"], att["job_id"], att["posting_id"], att["company"]) == (
        "REF-100", JID, JID, "acme")
    # no adapter for the source: no ref
    assert attention(cfg, conn)[0]["ref"] is None


def test_autopilot_imports_without_flask_or_jobwatch():
    import subprocess
    import sys
    code = ("import sys; sys.modules['flask'] = None; sys.modules['jobarr.feed'] = None; sys.modules['requests'] = None\n"
            "import jobarr.autopilot, jobarr.plugin_api\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       cwd=str(Path(__file__).resolve().parents[1]))
    assert r.returncode == 0, r.stderr


def test_queue_has_no_next_when_off(cfg, conn):
    from tests.conftest import switch_plugin
    plugins.load(cfg)
    _job(cfg)
    request_apply(conn, SRC, JID)
    _run(cfg, conn)
    assert queue_view(cfg, conn, SRC)["next"] is not None
    switch_plugin(cfg, SRC, False)
    view = queue_view(cfg, conn, SRC)
    assert view["next"] is None
    assert set(view) == {"next", "waiting", "needs_answers", "held_up", "stopped", "limit"}


def test_queue_view_items_carry_the_job_url(cfg, conn):
    _ready(cfg, conn)
    item = _q(cfg, conn)["next"]
    assert item["url"] == f"http://x/{JID}"
    # a job with no stored url gives "" (never None)
    w = db.write_conn(cfg.db_path)
    try:
        w.execute("UPDATE jobs SET url='' WHERE ats=? AND job_id=?", (SRC, JID))
        w.commit()
    finally:
        w.close()
    assert _q(cfg, conn)["next"]["url"] == ""


def test_queue_view_url_comes_from_the_companions_apply_url(cfg, conn):
    c2 = with_adapter(cfg, "applyurl", "def apply_url(self, job):\n    return job['url'] + '?apply=1'")
    _ready(c2, conn, source="applyurl")
    assert queue_view(c2, conn, "applyurl")["next"]["url"] == f"http://x/{JID}?apply=1"
    stored = db.read_conn(c2.db_path)
    try:
        # the stored url is not rewritten
        assert stored.execute("SELECT url FROM jobs WHERE ats='applyurl'").fetchone()[0] \
            == f"http://x/{JID}"
    finally:
        stored.close()


# ------------------------------------------------------------------ claim (atomic submit)
def test_claim_is_atomic_and_never_retried(cfg, conn):
    run = _ready(cfg, conn)
    stamp = get_row(conn, SRC, JID)["requested_at"]
    assert claim(conn, cfg, SRC, JID, run["id"], stamp) == (True, "claimed")
    row = get_row(conn, SRC, JID)
    assert row["status"] == "held_up" and row["held_step"] == "submit-unconfirmed"
    # a second client or profile gets nothing, and the job is not offered again
    ok, _ = claim(conn, cfg, SRC, JID, run["id"], stamp)
    assert ok is False
    assert _next_id(cfg, conn) is None
    # confirmation still ends it
    set_applied(conn, SRC, JID)
    assert get_row(conn, SRC, JID)["status"] == "applied"


@pytest.mark.parametrize("case", ["cancelled", "questions", "warnings", "run_id", "stale",
                                  "off", "ignored", "unknown"])
def test_claim_refused(cfg, conn, case):
    snap = {"questions": {"questions": ["Which project?"]},
            "warnings": {"warnings": ["R.pdf: 2 pages"]}}.get(case, {})
    run = _ready(cfg, conn, **snap)
    stamp, rid = get_row(conn, SRC, JID)["requested_at"], run["id"]
    if case == "cancelled":
        set_cancelled(conn, SRC, JID)
    elif case == "run_id":
        rid += 1
    elif case == "stale":
        stamp = "1999-01-01T00:00:00+00:00"
    elif case == "off":
        switch_plugin(cfg, SRC, False)
    elif case == "ignored":
        _user(cfg, "ignored")
    elif case == "unknown":
        assert claim(conn, cfg, SRC, "nope", rid, stamp)[0] is False
        return
    ok, reason = claim(conn, cfg, SRC, JID, rid, stamp)
    assert ok is False and reason
    assert get_row(conn, SRC, JID)["status"] == ("cancelled" if case == "cancelled" else "pending")


def test_enrollments_in_the_same_second_get_strictly_increasing_stamps(conn):
    stamps = [request_apply(conn, SRC, JID) for _ in range(5)]
    assert stamps == sorted(set(stamps))
    assert requeue(conn, SRC, JID) > stamps[-1]


def test_claim_needs_a_stamp(cfg, conn):
    run = _ready(cfg, conn)
    assert claim(conn, cfg, SRC, JID, run["id"]) == (False, "Missing request stamp.")
    assert claim(conn, cfg, SRC, JID, run["id"], "") == (False, "Missing request stamp.")
    assert get_row(conn, SRC, JID)["status"] == "pending"


def test_claim_lock_is_kept_by_send_requeue_and_cancel(cfg, conn):
    run = _ready(cfg, conn)
    stamp = get_row(conn, SRC, JID)["requested_at"]
    assert claim(conn, cfg, SRC, JID, run["id"], stamp)[0] is True
    before = get_row(conn, SRC, JID)
    assert request_apply(conn, SRC, JID) == before["requested_at"]
    assert requeue(conn, SRC, JID) is None
    assert set_cancelled(conn, SRC, JID) is False
    after = get_row(conn, SRC, JID)
    for k in ("status", "requested_at", "last_error", "retry_at", "attempts", "held_step"):
        assert after[k] == before[k], k
    assert claim(conn, cfg, SRC, JID, run["id"], stamp)[0] is False


def test_release_applied_keeps_the_submit_lock_of_a_claimed_row(cfg, conn):
    run = _ready(cfg, conn)
    stamp = get_row(conn, SRC, JID)["requested_at"]
    assert claim(conn, cfg, SRC, JID, run["id"], stamp)[0] is True
    set_applied(conn, SRC, JID)
    assert release_applied(conn, SRC, JID) is True
    row = get_row(conn, SRC, JID)
    assert (row["status"], row["held_step"], row["last_error"], row["retry_at"]) == (
        "held_up", "submit-unconfirmed", UNMARKED_REASON, None)
    assert request_apply(conn, SRC, JID) == stamp
    assert requeue(conn, SRC, JID) is None
    after = get_row(conn, SRC, JID)
    assert (after["status"], after["held_step"]) == ("held_up", "submit-unconfirmed")
    assert claim(conn, cfg, SRC, JID, run["id"], stamp)[0] is False


def test_request_apply_and_requeue_advance_past_a_newer_stored_stamp(conn):
    def future():
        return (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(timespec="microseconds")

    request_apply(conn, SRC, JID)
    newer = future()
    conn.execute("UPDATE autopilot SET requested_at=? WHERE source=? AND job_id=?",
                 (newer, SRC, JID))
    second = request_apply(conn, SRC, JID)
    assert second > newer and get_row(conn, SRC, JID)["requested_at"] == second
    newer = (datetime.fromisoformat(second) + timedelta(days=1)).isoformat(timespec="microseconds")
    conn.execute("UPDATE autopilot SET requested_at=? WHERE source=? AND job_id=?",
                 (newer, SRC, JID))
    third = requeue(conn, SRC, JID)
    assert third > newer and get_row(conn, SRC, JID)["requested_at"] == third
    assert not conn.in_transaction


def test_matching_timeout_report_updates_the_reason_only(cfg, conn):
    run = _ready(cfg, conn)
    stamp = get_row(conn, SRC, JID)["requested_at"]
    assert claim(conn, cfg, SRC, JID, run["id"], stamp)[0] is True
    assert set_held_up(conn, SRC, JID, "other", "package-save") is False
    assert get_row(conn, SRC, JID)["held_step"] == "submit-unconfirmed"
    assert set_held_up(conn, SRC, JID, "Submit was pressed once...", "submit-unconfirmed") is True
    row = get_row(conn, SRC, JID)
    assert (row["status"], row["held_step"], row["last_error"]) == (
        "held_up", "submit-unconfirmed", "Submit was pressed once...")


def _progress(conn):
    r = get_row(conn, SRC, JID)
    return (r["progress_step"], r["progress_detail"], r["progress_at"])


def test_request_apply_again_clears_stale_progress(conn):
    from jobarr.autopilot import set_progress
    request_apply(conn, SRC, JID)
    assert set_progress(conn, SRC, JID, "fill", "x")
    conn.execute("UPDATE autopilot SET status='cancelled' WHERE source=? AND job_id=?", (SRC, JID))
    request_apply(conn, SRC, JID)
    assert _progress(conn) == (None, None, None)


def test_request_apply_keeps_progress_on_locked_row(conn):
    from jobarr.autopilot import SUBMIT_CLAIMED_REASON, SUBMIT_LOCK_STEP, set_progress
    request_apply(conn, SRC, JID)
    conn.execute("UPDATE autopilot SET status='held_up', held_step=?, last_error=? WHERE job_id=?",
                 (SUBMIT_LOCK_STEP, SUBMIT_CLAIMED_REASON, JID))
    assert set_progress(conn, SRC, JID, "submit", "y")
    request_apply(conn, SRC, JID)
    assert _progress(conn)[0] == "submit"


def test_held_up_claimed_row_clears_progress_but_keeps_lock(conn):
    from jobarr.autopilot import SUBMIT_CLAIMED_REASON, SUBMIT_LOCK_STEP, set_progress
    request_apply(conn, SRC, JID)
    conn.execute("UPDATE autopilot SET status='held_up', held_step=?, last_error=? WHERE job_id=?",
                 (SUBMIT_LOCK_STEP, SUBMIT_CLAIMED_REASON, JID))
    assert set_progress(conn, SRC, JID, "submit", "y")
    assert set_held_up(conn, SRC, JID, "tab closed", None) is False
    row = get_row(conn, SRC, JID)
    assert _progress(conn) == (None, None, None)
    assert (row["status"], row["held_step"]) == ("held_up", SUBMIT_LOCK_STEP)
    assert row["last_error"] == SUBMIT_CLAIMED_REASON


def test_set_progress_rejects_retry_wait_and_refined_claim(conn):
    from jobarr.autopilot import SUBMIT_LOCK_STEP, set_progress
    request_apply(conn, SRC, JID)
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("UPDATE autopilot SET retry_at=? WHERE job_id=?", (future, JID))
    assert set_progress(conn, SRC, JID, "fill", "late") is False
    assert _progress(conn) == (None, None, None)
    conn.execute("UPDATE autopilot SET retry_at=NULL, status='held_up', held_step=?,"
                 " last_error='Timed out' WHERE job_id=?", (SUBMIT_LOCK_STEP, JID))
    assert set_progress(conn, SRC, JID, "fill", "late") is False
    assert _progress(conn) == (None, None, None)


# ------------------------------------------------------------------ claimed, waiting, canceled
def _claim_lock(conn):
    from jobarr.autopilot import SUBMIT_CLAIMED_REASON, SUBMIT_LOCK_STEP, set_progress
    conn.execute("UPDATE autopilot SET status='held_up', held_step=?, last_error=? WHERE job_id=?",
                 (SUBMIT_LOCK_STEP, SUBMIT_CLAIMED_REASON, JID))
    assert set_progress(conn, SRC, JID, "submit", "Pressing Submit")


def test_a_claimed_job_is_in_flight_not_needing_you(cfg, conn):
    from jobarr.autopilot import is_claimed
    _ready(cfg, conn)
    _claim_lock(conn)
    assert is_claimed(get_row(conn, SRC, JID))
    assert attention(cfg, conn) == []
    got = queued(cfg, conn)
    assert [(q["job_id"], q["state"]) for q in got] == [(JID, "applying")]
    assert got[0]["progress"]["step"] == "submit"
    # a held-up row with another reason is still the user's
    conn.execute("UPDATE autopilot SET last_error='something else' WHERE job_id=?", (JID,))
    assert queued(cfg, conn) == [] and [a["job_id"] for a in attention(cfg, conn)] == [JID]


def test_a_claimed_job_is_not_ready_to_apply(cfg, conn):
    from jobarr.ready import ready_to_apply
    _ready(cfg, conn)
    _claim_lock(conn)
    assert ready_to_apply(cfg, conn) == []


def test_queue_view_has_ref_and_waiting_states(cfg, conn, demo):
    reg = plugins.load(demo)
    _sent(cfg, conn, "queued", job_id="j1")  # tailoring
    _ready(cfg, conn, job_id="j2")           # ready, retry delay
    later = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
    _set_row(conn, job_id="j2", retry_at=later)
    waiting = {w["job_id"]: w for w in _q(cfg, conn, registry=reg)["waiting"]}
    assert {j: w["state"] for j, w in waiting.items()} == {"j1": "tailoring", "j2": "retry_wait"}
    assert waiting["j1"]["ref"] == "REF-j1"
    assert queued(cfg, conn, registry=reg)[0]["ref"] == "REF-j1"


def test_a_canceled_tailoring_run_reads_canceled_not_failed(cfg, conn):
    _sent(cfg, conn, "canceled")
    qs = queue_state(cfg, conn, SRC, JID)
    assert (qs["state"], qs["label"]) == ("tailor_canceled", "Tailoring canceled")
    assert [(a["status"], a["label"]) for a in attention(cfg, conn)] == [
        ("tailor_canceled", "Tailoring canceled")]
    assert [s["job_id"] for s in _q(cfg, conn)["stopped"]] == [JID]
