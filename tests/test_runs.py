from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from jobarr import runs


@pytest.fixture
def conn(tmp_path):
    c = runs.connect(str(tmp_path / "sub" / "jobhub.db"))
    yield c
    c.close()


def _mk(conn, name):
    return runs.create_run(
        conn, kind="apply", inbox_relpath=f"jobs/inbox/{name}.txt",
        company="Acme", title="Eng",
    )


def test_create_and_claim_fifo(conn):
    a = _mk(conn, "a")
    b = _mk(conn, "b")
    r1 = runs.claim_next(conn)
    assert r1["id"] == a and r1["status"] == "running"
    assert r1["out_folder"] == "out/a" and r1["started_at"]
    assert runs.claim_next(conn)["id"] == b
    assert runs.claim_next(conn) is None


def test_duplicate_inbox_blocked_while_active(conn):
    a = _mk(conn, "a")
    with pytest.raises(runs.DuplicateRun):
        _mk(conn, "a")
    runs.claim_next(conn)
    with pytest.raises(runs.DuplicateRun):
        _mk(conn, "a")
    runs.finish_run(conn, a, "done")
    assert _mk(conn, "a") != a
    assert runs.get_run(conn, a)["finished_at"]


def test_recover_orphaned_running(conn):
    a = _mk(conn, "a")
    runs.claim_next(conn)
    assert runs.recover_orphans(conn) == 1
    r = runs.get_run(conn, a)
    assert r["status"] == "failed" and r["error"] == "worker restarted during run"


def test_cancel_queued_now_running_on_request(conn):
    a = _mk(conn, "a")
    b = _mk(conn, "b")
    assert runs.cancel_run(conn, b) == "canceled"
    assert runs.get_run(conn, b)["status"] == "canceled"
    runs.claim_next(conn)
    assert runs.cancel_run(conn, a) == "stopping"
    assert runs.get_run(conn, a)["status"] == "running"


def test_worker_state_stale(conn):
    assert runs.get_worker_state(conn)["state"] == "offline"
    assert runs.get_worker_state(conn)["stale"] is True
    runs.set_worker_state(conn, "idle")
    assert runs.get_worker_state(conn)["stale"] is False
    assert runs.get_worker_state(conn, stale_after_s=60)["stale"] is False
    old = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat(timespec="seconds")
    conn.execute("UPDATE worker_state SET updated_at=?", (old,))
    conn.commit()
    assert runs.get_worker_state(conn, stale_after_s=60)["stale"] is True


def test_list_and_latest_by_job(conn):
    job = {"ats": "gh", "company": "acme", "job_id": "1"}
    a = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                        company="Acme", title="E", job=job, batch_id="b1",
                        answers={"q": "x"})
    runs.finish_run(conn, a, "failed", error="boom")
    b = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                        company="Acme", title="E", job=job, force=True)
    assert [r["id"] for r in runs.list_runs(conn)] == [b, a]
    assert [r["id"] for r in runs.list_runs(conn, batch_id="b1")] == [a]
    assert runs.latest_by_job(conn)[("gh", "acme", "1")]["id"] == b
    runs.finish_run(conn, b, "done", fit=7)
    assert runs.get_run(conn, b)["fit"] == 7


def test_duplicate_job_blocked_while_active_across_inbox_files(conn):
    job = {"ats": "greenhouse", "company": "acme", "job_id": "1"}
    a = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                        company="Acme", title="Eng", job=job)
    with pytest.raises(runs.DuplicateRun):
        runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a-2.txt",
                        company="Acme", title="Eng", job=job)
    # A different job is fine.
    runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/b.txt",
                    company="Acme", title="Eng", job={**job, "job_id": "2"})
    runs.claim_next(conn)
    with pytest.raises(runs.DuplicateRun):
        runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a-2.txt",
                        company="Acme", title="Eng", job=job)
    runs.finish_run(conn, a, "done")
    assert runs.create_run(conn, kind="revise", inbox_relpath="jobs/inbox/a.txt",
                           company="Acme", title="Eng", job=job) != a
    assert len(runs.list_runs(conn)) == 3


def _raw_queued(conn, out_folder, kind="revise"):
    """A queued run for an out folder that may already have a running one (create_run refuses that)."""
    cur = conn.execute(
        "INSERT INTO runs (kind, inbox_relpath, out_folder, status, created_at)"
        " VALUES (?, ?, ?, 'queued', ?)",
        (kind, f"jobs/inbox/{out_folder[4:]}.txt", out_folder, "2026-11-12T00:00:00+00:00"))
    return int(cur.lastrowid)


def test_claim_skips_busy_folder(conn):
    a = _mk(conn, "x")
    assert runs.claim_next(conn)["id"] == a
    _raw_queued(conn, "out/x")
    c = _mk(conn, "y")
    assert runs.claim_next(conn)["id"] == c
    assert runs.claim_next(conn) is None


def test_claim_takes_folder_once_free(conn):
    a = _mk(conn, "x")
    runs.claim_next(conn)
    b = _raw_queued(conn, "out/x")
    runs.finish_run(conn, a, "done")
    assert runs.claim_next(conn)["id"] == b


def test_worker_state_active_list(conn):
    runs.set_worker_state(conn, "running", active=[3, 5])
    st = runs.get_worker_state(conn)
    assert st["active"] == [3, 5] and st["run_id"] == 3 and st["limit_until"] is None
    runs.set_worker_state(conn, "running", 7)
    assert runs.get_worker_state(conn)["active"] == [7]
    runs.set_worker_state(conn, "limit_wait", limit_until="2026-11-12T23:00:00+00:00")
    st = runs.get_worker_state(conn)
    assert st["active"] == [] and st["run_id"] is None and st["limit_until"] == "2026-11-12T23:00:00+00:00"


def test_no_worker_state_has_active(conn):
    st = runs.get_worker_state(conn)
    assert st["active"] == [] and st["limit_until"] is None


def test_migration_adds_columns(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE runs (id INTEGER PRIMARY KEY, batch_id TEXT, kind TEXT NOT NULL,"
        " inbox_relpath TEXT NOT NULL, out_folder TEXT NOT NULL, company TEXT NOT NULL DEFAULT '',"
        " title TEXT NOT NULL DEFAULT '', job_ats TEXT, job_company TEXT, job_id TEXT,"
        " force INTEGER NOT NULL DEFAULT 0, answers_json TEXT, parent_id INTEGER, status TEXT NOT NULL,"
        " fit INTEGER, error TEXT, created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT);"
        "CREATE TABLE worker_state (id INTEGER PRIMARY KEY CHECK (id = 1), state TEXT NOT NULL,"
        " run_id INTEGER, updated_at TEXT NOT NULL);"
        "INSERT INTO worker_state VALUES (1, 'idle', NULL, '2026-11-12T00:00:00+00:00');")
    old.close()
    c = runs.connect(path)
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(runs)")}
        assert "limit_strikes" in cols
        wcols = {r[1] for r in c.execute("PRAGMA table_info(worker_state)")}
        assert {"active_json", "limit_until"} <= wcols
        assert runs.get_worker_state(c)["active"] == []
    finally:
        c.close()
    runs.connect(path).close()  # a second connect is a no-op


def test_requeue_for_limit_three_strikes(conn):
    a = _mk(conn, "a")
    for _ in range(2):
        runs.claim_next(conn)
        assert runs.requeue_for_limit(conn, a, "limit hit") == "queued"
        row = runs.get_run(conn, a)
        assert row["status"] == "queued" and row["started_at"] is None
    runs.claim_next(conn)
    assert runs.requeue_for_limit(conn, a, "limit hit") == "failed"
    row = runs.get_run(conn, a)
    assert row["status"] == "failed" and row["error"] == "limit hit" and row["limit_strikes"] == 3


def test_done_resets_limit_strikes(conn):
    a = _mk(conn, "a")
    runs.claim_next(conn)
    runs.requeue_for_limit(conn, a, "limit hit")
    runs.claim_next(conn)
    runs.finish_run(conn, a, "done")
    assert runs.get_run(conn, a)["limit_strikes"] == 0


def test_fail_lost_fails_only_running_runs_outside_the_active_set(conn):
    a, b, c = _mk(conn, "a"), _mk(conn, "b"), _mk(conn, "c")
    assert runs.claim_next(conn)["id"] == a
    assert runs.claim_next(conn)["id"] == b
    assert runs.fail_lost(conn, [a], "lost") == 1
    assert runs.get_run(conn, a)["status"] == "running"
    r = runs.get_run(conn, b)
    assert r["status"] == "failed" and r["error"] == "lost" and r["finished_at"]
    assert runs.get_run(conn, c)["status"] == "queued"


def test_fail_lost_with_no_active_runs(conn):
    a = _mk(conn, "a")
    runs.claim_next(conn)
    assert runs.fail_lost(conn, [], "lost") == 1
    assert runs.get_run(conn, a)["status"] == "failed"
    assert runs.fail_lost(conn, [], "lost") == 0


def test_change_request_column_added(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE runs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL,"
        " inbox_relpath TEXT NOT NULL, out_folder TEXT NOT NULL, status TEXT NOT NULL,"
        " created_at TEXT NOT NULL);")
    old.close()
    c = runs.connect(path)
    try:
        assert "change_request" in {r[1] for r in c.execute("PRAGMA table_info(runs)")}
    finally:
        c.close()


def test_list_runs_search(conn):
    a = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                        company="Stripe", title="Backend Intern")
    b = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/b.txt",
                        company="Shopify", title="Data 50% Intern")
    assert [r["id"] for r in runs.list_runs(conn, q="stripe")] == [a]
    assert [r["id"] for r in runs.list_runs(conn, q="  intern ")] == [b, a]
    assert [r["id"] for r in runs.list_runs(conn, q="stripe backend")] == [a]  # words span both
    assert runs.list_runs(conn, q="stripe data") == []
    assert [r["id"] for r in runs.list_runs(conn, q="50%")] == [b]  # literal, not a wildcard
    assert runs.list_runs(conn, q="5_%") == []
    assert [r["id"] for r in runs.list_runs(conn, q=f"#{b}")] == [b]
    assert [r["id"] for r in runs.list_runs(conn, q="")] == [b, a]


def test_run_for_application(conn):
    job = {"ats": "gh", "company": "acme", "job_id": "1"}
    old = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                          company="Acme", title="Eng", job=job)
    runs.finish_run(conn, old, "done", fit=6)
    failed = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                             company="Acme", title="Eng", job=job, force=True)
    runs.finish_run(conn, failed, "failed", error="x")
    pasted = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/p.txt",
                             company="Initech", title="QA Intern")
    runs.finish_run(conn, pasted, "done", fit=5)
    find = runs.run_for_application
    assert find(conn, {"run_id": 99}) == 99
    assert find(conn, {"posting_key": "gh/acme/1"}) == old  # a finished run beats a newer failed one
    assert find(conn, {"posting_key": "gh/acme/2", "company": "x", "role": "y"}) is None
    assert find(conn, {"posting_key": None, "company": " initech", "role": "qa intern"}) == pasted
    assert find(conn, {"posting_key": None, "company": "Initech", "role": ""}) is None


def _mkdone(conn, company, title, job=None, status="done"):
    rid = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/x.txt",
                          company=company, title=title, job=job, force=True)
    runs.finish_run(conn, rid, status, fit=5)
    return rid


def test_run_for_application_never_links_another_job(conn):
    one = _mkdone(conn, "Acme", "SWE Intern", {"ats": "gh", "company": "acme", "job_id": "1"})
    find = runs.run_for_application
    base = {"company": "Acme", "role": "SWE Intern"}
    assert find(conn, {**base, "posting_key": "gh/acme/1"}) == one
    assert find(conn, {**base, "posting_key": "gh/acme/2"}) is None  # same title, other job
    assert find(conn, {**base, "posting_key": "https://jobs.example/1"}) is None
    assert find(conn, {**base, "posting_key": None}) is None  # board runs never match by title


def test_run_for_application_pasted_runs(conn):
    one = _mkdone(conn, "Initech", "QA Intern")
    app = {"posting_key": None, "company": "initech ", "role": "qa intern"}
    assert runs.run_for_application(conn, app) == one
    _mkdone(conn, "Initech", "QA Intern")
    assert runs.run_for_application(conn, app) is None  # ambiguous
    # a run made after the row was applied is not its run
    solo = _mkdone(conn, "Umbrella", "Dev")
    late = {"posting_key": None, "company": "Umbrella", "role": "Dev",
            "created_at": "2000-01-01T00:00:00+00:00", "applied_at": None}
    assert runs.run_for_application(conn, late) is None
    assert runs.run_for_application(conn, {**late, "created_at": "2999-01-01T00:00:00+00:00"}) == solo


def test_list_runs_huge_id_and_word_cap(conn):
    a = _mkdone(conn, "Acme", "Eng")
    assert runs.list_runs(conn, q="99999999999999999999") == []
    assert [r["id"] for r in runs.list_runs(conn, q=str(a))] == [a]
    assert [r["id"] for r in runs.list_runs(conn, q="acme " + "zzz " * 40)] == []
    assert [r["id"] for r in runs.list_runs(conn, q="acme " + "e " * 30)] == [a]  # words past 20 ignored
