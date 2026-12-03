"""job_state: the extension picker's per-job state from the runs table."""

from __future__ import annotations

from pathlib import Path

from jobarr import runs
from jobarr.jobstate import job_state
from tests.test_api_runs import ACME, _make_run, _write_snapshot

KEY = (ACME["ats"], ACME["company"], ACME["job_id"])


def _state(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return job_state(cfg, conn, KEY)
    finally:
        conn.close()


def _done_with_pdfs(cfg, **snap):
    run = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, run, **snap)
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "R.pdf").write_bytes(b"%PDF")
    (out / "C.pdf").write_bytes(b"%PDF")
    return run


def test_none(cfg):
    assert _state(cfg) == {"state": "none", "run_id": None, "open_questions": False, "warnings": False}


def test_tailoring_when_queued(cfg):
    run = _make_run(cfg, "queued", job=ACME)
    assert _state(cfg) == {"state": "tailoring", "run_id": run["id"], "open_questions": False, "warnings": False}


def test_tailoring_when_revise_running_after_done(cfg):
    _done_with_pdfs(cfg)
    run = _make_run(cfg, "running", job=ACME)
    s = _state(cfg)
    assert s["state"] == "tailoring" and s["run_id"] == run["id"]


def test_ready_with_pdfs(cfg):
    run = _done_with_pdfs(cfg)
    assert _state(cfg) == {"state": "ready", "run_id": run["id"], "open_questions": False, "warnings": False}


def test_ready_open_questions(cfg):
    run = _done_with_pdfs(cfg, questions=["Which project?"])
    assert _state(cfg) == {"state": "ready", "run_id": run["id"], "open_questions": True, "warnings": False}


def test_skipped(cfg):
    run = _make_run(cfg, "skipped", job=ACME)
    assert _state(cfg) == {"state": "skipped", "run_id": run["id"], "open_questions": False, "warnings": False}


def test_failed_then_nothing_done(cfg):
    run = _make_run(cfg, "failed", job=ACME)
    assert _state(cfg) == {"state": "failed", "run_id": run["id"], "open_questions": False, "warnings": False}


def test_done_without_pdfs_is_failed(cfg):
    run = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, run)
    assert _state(cfg) == {"state": "failed", "run_id": run["id"], "open_questions": False, "warnings": False}


def test_open_questions_false_when_newer_done_run(cfg):
    old = _done_with_pdfs(cfg, questions=["Which project?"])
    _make_run(cfg, "done", job=ACME)  # newer done run, no snapshot: not ready, but supersedes
    assert _state(cfg) == {"state": "ready", "run_id": old["id"], "open_questions": False, "warnings": False}


def test_canceled_is_failed(cfg):
    run = _make_run(cfg, "canceled", job=ACME)
    assert _state(cfg) == {"state": "failed", "run_id": run["id"], "open_questions": False, "warnings": False}


def test_done_then_newer_failed_is_ready(cfg):
    done = _done_with_pdfs(cfg)
    _make_run(cfg, "failed", job=ACME)
    assert _state(cfg) == {"state": "ready", "run_id": done["id"], "open_questions": False, "warnings": False}


def test_other_key_is_none(cfg):
    _done_with_pdfs(cfg)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        assert job_state(cfg, conn, ("lever", "other", "2"))["state"] == "none"
    finally:
        conn.close()


def test_newest_skipped_wins_over_older_ready(cfg):
    _done_with_pdfs(cfg)
    run = _make_run(cfg, "skipped", job=ACME)
    assert _state(cfg) == {"state": "skipped", "run_id": run["id"], "open_questions": False, "warnings": False}


def test_job_state_warnings_hold(cfg):
    run = _done_with_pdfs(cfg, warnings=["R.pdf: 2 pages"])
    assert _state(cfg) == {"state": "ready", "run_id": run["id"], "open_questions": False,
                           "warnings": True}


def test_job_state_warnings_ok_releases(cfg):
    _done_with_pdfs(cfg, warnings=["R.pdf: 2 pages"], warnings_ok=True)
    assert _state(cfg)["warnings"] is False


def test_old_result_without_warnings_not_held(cfg):
    _done_with_pdfs(cfg)
    assert _state(cfg)["warnings"] is False
