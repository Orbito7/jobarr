"""Mark applied, un-marking, and the autopilot / I-applied-myself path write the
applications table."""

from __future__ import annotations

import pytest

from jobarr import applications as apps
from jobarr import runs
from tests.conftest import EXT_HEADERS as H, ready_demo_run, run_rows


def _apps(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return apps.list_apps(conn)
    finally:
        conn.close()


def _status(c, value, job_id="1"):
    r = c.post("/api/jobs/status",
               json={"ats": "greenhouse", "company": "acme", "job_id": job_id, "value": value})
    assert r.status_code == 200
    return r


def test_mark_applied_creates_applied_row(app, cfg):
    c = app.test_client()
    _status(c, "applied")
    rows = _apps(cfg)
    assert len(rows) == 1
    a = rows[0]
    assert a["posting_key"] == "greenhouse/acme/1" and a["status"] == "applied"
    assert (a["company"], a["role"], a["posting_url"]) == ("Acme", "SWE Intern", "http://x/1")


def test_mark_applied_advances_prepared_row(app, cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        i = apps.record_prepared(conn, posting_key="greenhouse/acme/1", company="Acme",
                                 role="SWE Intern", source="greenhouse", posting_url=None,
                                 fit_notes="fit 7/10", run_id=None)
    finally:
        conn.close()
    _status(app.test_client(), "applied")
    rows = _apps(cfg)
    assert [r["id"] for r in rows] == [i] and rows[0]["status"] == "applied"


def test_unmark_applied_reverts(app, cfg):
    c = app.test_client()
    _status(c, "applied")
    _status(c, "interested")
    assert _apps(cfg) == []  # the mark created the row; taking it back archives it


def test_unmark_leaves_oa_alone(app, cfg):
    c = app.test_client()
    _status(c, "applied")
    conn = runs.connect(cfg.runs.runs_db)
    try:
        apps.set_status(conn, _apps(cfg)[0]["id"], "OA", "home")
    finally:
        conn.close()
    _status(c, "")
    assert _apps(cfg)[0]["status"] == "OA"


def test_autopilot_applied_records_application(ext, cfg):
    ready_demo_run(cfg, ext)
    r = ext.post("/api/ext/demo/queue/100", headers=H, json={"result": "applied"})
    assert r.status_code == 200
    company = run_rows(cfg)[0]["job_company"]
    rows = _apps(cfg)
    applied = [a for a in rows if a["posting_key"] == f"demo/{company}/100"]
    assert len(applied) == 1 and applied[0]["status"] == "applied"
    conn = runs.connect(cfg.runs.runs_db)
    try:
        ev = conn.execute("SELECT via FROM application_events WHERE application_id=?"
                          " ORDER BY id DESC LIMIT 1", (applied[0]["id"],)).fetchone()
    finally:
        conn.close()
    assert ev["via"] == "autopilot"


def _prepared_row(conn):
    return apps.record_prepared(conn, posting_key="k/1", company="Acme", role="R", source="x",
                                posting_url=None, fit_notes="", run_id=None)


def test_closed_from_prepared_does_not_stamp_applied(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        i = _prepared_row(conn)
        apps.set_status(conn, i, "closed", "tracker")
        assert apps.get(conn, i)["applied_at"] is None
    finally:
        conn.close()


def test_closed_after_applied_keeps_applied_at(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        i = _prepared_row(conn)
        apps.set_status(conn, i, "applied", "tracker")
        first = apps.get(conn, i)["applied_at"]
        assert first
        apps.set_status(conn, i, "closed", "tracker")
        assert apps.get(conn, i)["applied_at"] == first
    finally:
        conn.close()


@pytest.mark.parametrize("s", ["ghosted", "withdrew", "declined"])
def test_new_sent_statuses_stamp_applied(cfg, s):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        i = _prepared_row(conn)
        apps.set_status(conn, i, s, "tracker")
        assert apps.get(conn, i)["applied_at"]
    finally:
        conn.close()


def test_insert_closed_does_not_stamp_applied(cfg):
    # No public writer passes `closed` (only the CSV import calls _insert with a given
    # status), so this tests _insert directly.
    conn = runs.connect(cfg.runs.runs_db)
    try:
        apps.ensure_table(conn)
        i = apps._insert(conn, posting_key="k/2", company="A", role="R", source="x",
                         posting_url=None, status="closed", via="import")
        assert apps.get(conn, i)["applied_at"] is None
    finally:
        conn.close()


def test_record_applied_turns_never_applied_closed_row_into_applied(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        i = _prepared_row(conn)
        apps.set_status(conn, i, "closed", "tracker")
        assert apps.get(conn, i)["applied_at"] is None
        apps.record_applied(conn, posting_key="k/1", company="Acme", role="R", source="x",
                            posting_url=None, via="tracker")
        row = apps.get(conn, i)
        assert row["status"] == "applied" and row["applied_at"]
        ev = apps._latest_event(conn, i)
        apps.undo(conn, ev["id"])
        row = apps.get(conn, i)
        assert row["status"] == "closed" and row["applied_at"] is None
    finally:
        conn.close()


def test_record_applied_leaves_applied_then_closed_row_alone(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        i = _prepared_row(conn)
        apps.set_status(conn, i, "applied", "tracker")
        apps.set_status(conn, i, "closed", "tracker")
        apps.record_applied(conn, posting_key="k/1", company="Acme", role="R", source="x",
                            posting_url=None, via="tracker")
        assert apps.get(conn, i)["status"] == "closed"
    finally:
        conn.close()
