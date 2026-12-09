"""SQLite run queue (jobhub.db). The web app enqueues; a background worker
claims. Stdlib only: it runs in a container without flask/jobwatch."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

RUN_STATUSES = ("queued", "running", "done", "skipped", "failed", "canceled")
KINDS = ("apply", "revise")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    batch_id TEXT,
    kind TEXT NOT NULL,
    inbox_relpath TEXT NOT NULL,
    out_folder TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    job_ats TEXT,
    job_company TEXT,
    job_id TEXT,
    force INTEGER NOT NULL DEFAULT 0,
    answers_json TEXT,
    parent_id INTEGER,
    status TEXT NOT NULL,
    fit INTEGER,
    error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY,
    topic TEXT NOT NULL,
    fact TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS resume_versions (
    id INTEGER PRIMARY KEY,
    content TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    parent_id INTEGER,
    source TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resume_drafts (
    id INTEGER PRIMARY KEY,
    base_version_id INTEGER NOT NULL,
    mode TEXT NOT NULL,
    request TEXT NOT NULL DEFAULT '',
    fact_ids_json TEXT,
    content TEXT,
    sha256 TEXT,
    layout_unlocked INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    check_json TEXT,
    checked_sha TEXT,
    summary_json TEXT,
    error TEXT,
    retry_after TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state TEXT NOT NULL,
    run_id INTEGER,
    updated_at TEXT NOT NULL
);
"""


class DuplicateRun(Exception):
    """A queued or running run already exists for this inbox file or job."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: autocommit, so we control BEGIN IMMEDIATE ourselves.
    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    # Switching a brand-new file to WAL can fail with "database is locked"
    # right away (no busy wait) when another process is creating it at the
    # same moment, e.g. web app and worker starting together. Retry briefly.
    for attempt in range(100):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or attempt == 99:
                conn.close()
                raise
            time.sleep(0.05)
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_SCHEMA)
    _add_columns(conn)
    return conn


# Columns added after the first release: (table, column, definition).
_ADDED = (
    ("runs", "limit_strikes", "INTEGER NOT NULL DEFAULT 0"),
    ("worker_state", "active_json", "TEXT"),
    ("worker_state", "limit_until", "TEXT"),
    ("runs", "master_version_id", "INTEGER"),
    ("resume_drafts", "details_json", "TEXT"),
    ("runs", "footer", "INTEGER"),  # NULL on rows from before the per-application footer
    ("runs", "change_request", "TEXT"),  # what the user asked to change; NULL when none
    ("runs", "cancel_requested_at", "TEXT"),  # set while running: the worker stops the run
    ("runs", "archived_at", "TEXT"),  # set when the user removed the run from Runs (Undo clears it)
)


def _add_columns(conn: sqlite3.Connection) -> None:
    for table, col, decl in _ADDED:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col in have:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError as e:
            # another connection added it between the check and the ALTER
            if "duplicate column" not in str(e):
                raise


def create_run(
    conn: sqlite3.Connection,
    *,
    kind: str,
    inbox_relpath: str,
    company: str,
    title: str,
    job: Optional[dict] = None,
    force: bool = False,
    batch_id: Optional[str] = None,
    answers: Optional[dict] = None,
    parent_id: Optional[int] = None,
    footer: Optional[bool] = None,
    change_request: Optional[str] = None,
) -> int:
    job = job or {}
    out_folder = "out/" + Path(inbox_relpath).stem
    conn.execute("BEGIN IMMEDIATE")
    try:
        dup = conn.execute(
            "SELECT 1 FROM runs WHERE inbox_relpath=? AND status IN ('queued','running')",
            (inbox_relpath,),
        ).fetchone()
        if dup:
            raise DuplicateRun(inbox_relpath)
        if job.get("ats") and job.get("company") and job.get("job_id"):
            # Same transaction as the insert, so two requests for one job
            # (each with its own inbox file) can't both queue.
            dup = conn.execute(
                "SELECT 1 FROM runs WHERE job_ats=? AND job_company=? AND job_id=?"
                " AND status IN ('queued','running')",
                (job["ats"], job["company"], job["job_id"]),
            ).fetchone()
            if dup:
                raise DuplicateRun(f"{job['ats']}/{job['company']}/{job['job_id']}")
        cur = conn.execute(
            "INSERT INTO runs (batch_id, kind, inbox_relpath, out_folder, company, title,"
            " job_ats, job_company, job_id, force, answers_json, parent_id, footer, change_request, status, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'queued', ?)",
            (
                batch_id, kind, inbox_relpath, out_folder, company, title,
                job.get("ats"), job.get("company"), job.get("job_id"),
                1 if force else 0,
                json.dumps(answers) if answers is not None else None,
                parent_id, None if footer is None else (1 if footer else 0),
                change_request, _now(),
            ),
        )
        conn.execute("COMMIT")
        return int(cur.lastrowid)
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def get_run(conn: sqlite3.Connection, run_id: int) -> Optional[dict]:
    row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return dict(row) if row else None


def superseded_by(conn: sqlite3.Connection, row: dict) -> Optional[int]:
    """The next run for the same out folder that is live or finished
    cleanly. Its answers (or its fresh apply) already replaced this run's
    result, so answering this one would fold answers in twice."""
    hit = conn.execute(
        "SELECT id FROM runs WHERE out_folder=? AND id>?"
        " AND status IN ('queued','running','done') ORDER BY id ASC LIMIT 1",
        (row["out_folder"], row["id"]),
    ).fetchone()
    return int(hit["id"]) if hit else None


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_runs(
    conn: sqlite3.Connection, batch_id: Optional[str] = None, limit: int = 100,
    q: Optional[str] = None, archived: bool = False,
) -> list[dict]:
    """Newest first. Removed (archived) runs are left out; `archived` lists only those. `q` keeps the runs whose company and title together contain every word
    of it (case-insensitive, literal), or whose id it names (`42` or `#42`)."""
    sql, args = "SELECT * FROM runs WHERE archived_at IS " + ("NOT NULL" if archived else "NULL"), []
    if batch_id is not None:
        sql += " AND batch_id=?"
        args.append(batch_id)
    words = (q or "").split()[:20]
    if words:
        num = words[0].lstrip("#")
        match = " AND ".join(["(company || ' ' || title) LIKE ? ESCAPE '\\'"] * len(words))
        args += [_like(w) for w in words]
        if len(words) == 1 and num.isdigit() and int(num) < 2**63:
            match = f"({match}) OR id=?"
            args.append(int(num))
        sql += f" AND ({match})"
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _ts(value: object) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _norm(text: object) -> str:
    return str(text or "").strip().lower()


def application_resolver(conn: sqlite3.Connection):
    """A function app -> run id (or None) for Tracker rows, from one query over the runs.
    Never links a row to another job's run:
    - its own run_id wins;
    - a jobwatch key `ats/company/job_id` takes the newest run of that exact job (a finished
      one first), else nothing;
    - any other key (a URL) matches no run;
    - a row with no key takes the one finished pasted run (no job ids) with the same company
      and title, made no later than the row was applied (or created), and nothing when
      several such runs exist."""
    by_key: dict = {}
    pasted: dict = {}
    for r in conn.execute(
        "SELECT id, status, company, title, job_ats, job_company, job_id, created_at"
        " FROM runs ORDER BY id ASC"
    ):
        if r["job_ats"] is not None:
            if r["job_company"] is None or r["job_id"] is None:
                continue
            k = (r["job_ats"], r["job_company"], r["job_id"])
            old = by_key.get(k)
            if old is None or r["status"] == "done" or old[1] != "done":
                by_key[k] = (r["id"], r["status"])  # ascending ids: newest wins, done beats not
        elif r["status"] == "done":
            pasted.setdefault((_norm(r["company"]), _norm(r["title"])), []).append(
                (r["id"], r["created_at"]))

    def resolve(app: dict) -> Optional[int]:
        if app.get("run_id"):
            return app["run_id"]
        key = app.get("posting_key") or ""
        if key:
            parts = key.split("/", 2)
            if len(parts) == 3 and not key.startswith("http"):
                hit = by_key.get(tuple(parts))
                return hit[0] if hit else None
            return None
        cands = pasted.get((_norm(app.get("company")), _norm(app.get("role"))), [])
        if not cands or not _norm(app.get("company")) or not _norm(app.get("role")):
            return None
        if app.get("created_at"):
            limit = _ts(app.get("applied_at") or app["created_at"])
            if limit is not None:
                cands = [c for c in cands if (_ts(c[1]) or limit) <= limit]
        return cands[0][0] if len(cands) == 1 else None

    return resolve


def run_for_application(conn: sqlite3.Connection, app: dict) -> Optional[int]:
    """The run to open for a Tracker row, or None when none is certainly its own
    (see `application_resolver`)."""
    if app.get("run_id"):
        return app["run_id"]
    return application_resolver(conn)(app)


def latest_by_job(conn: sqlite3.Connection) -> dict:
    out: dict = {}
    cur = conn.execute(
        "SELECT * FROM runs WHERE job_ats IS NOT NULL AND job_company IS NOT NULL"
        " AND job_id IS NOT NULL AND archived_at IS NULL ORDER BY id ASC"
    )
    for r in cur.fetchall():
        out[(r["job_ats"], r["job_company"], r["job_id"])] = dict(r)
    return out


def claim_next(conn: sqlite3.Connection) -> Optional[dict]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        # never two runs for one out folder at once (an apply and its revise, say)
        row = conn.execute(
            "SELECT id FROM runs q WHERE q.status='queued' AND NOT EXISTS ("
            " SELECT 1 FROM runs r WHERE r.status='running' AND r.out_folder=q.out_folder)"
            " ORDER BY q.id ASC LIMIT 1"
        ).fetchone()
        if not row:
            conn.execute("COMMIT")
            return None
        conn.execute(
            "UPDATE runs SET status='running', started_at=? WHERE id=?",
            (_now(), row["id"]),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return get_run(conn, row["id"])


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    status: str,
    *,
    fit: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    if status not in RUN_STATUSES:
        raise ValueError(f"invalid status {status!r}")
    conn.execute(
        "UPDATE runs SET status=?, fit=?, error=?, finished_at=?,"
        " limit_strikes = CASE WHEN ?='done' THEN 0 ELSE limit_strikes END WHERE id=?",
        (status, fit, error, _now(), status, run_id),
    )


def requeue_for_limit(conn: sqlite3.Connection, run_id: int, error: str,
                      max_strikes: int = 3) -> str:
    """A run that hit the Claude usage limit goes back in the queue; the `max_strikes`-th hit
    in a row fails it with `error`. Returns the new status."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE runs SET limit_strikes = limit_strikes + 1 WHERE id=?", (run_id,))
        row = conn.execute("SELECT limit_strikes FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is not None and row[0] >= max_strikes:
            conn.execute("UPDATE runs SET status='failed', error=?, finished_at=? WHERE id=?",
                         (error, _now(), run_id))
            status = "failed"
        else:
            conn.execute("UPDATE runs SET status='queued', started_at=NULL WHERE id=?", (run_id,))
            status = "queued"
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return status


def cancel_run(conn: sqlite3.Connection, run_id: int) -> Optional[str]:
    """Cancel a run. A queued run is canceled at once ("canceled"). A running run only gets
    `cancel_requested_at`: the worker sees it within a poll, kills the run and finishes it
    canceled ("stopping"; asking again changes nothing). None: it already finished."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
        outcome = None
        if row is not None and row["status"] == "queued":
            conn.execute("UPDATE runs SET status='canceled', finished_at=? WHERE id=?",
                         (_now(), run_id))
            outcome = "canceled"
        elif row is not None and row["status"] == "running":
            conn.execute("UPDATE runs SET cancel_requested_at=COALESCE(cancel_requested_at, ?)"
                         " WHERE id=?", (_now(), run_id))
            outcome = "stopping"
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return outcome


ARCHIVABLE = ("failed", "canceled", "skipped")


def archive_run(conn: sqlite3.Connection, run_id: int, archived: bool = True) -> bool:
    """Removes a run from the Runs page (or brings it back). Only the row is marked; its files
    stay. False when the run is missing, not in a state that allows it, or already in the
    wanted state."""
    stamp = _now() if archived else None
    cond = "archived_at IS NULL" if archived else "archived_at IS NOT NULL"
    status = f" AND status IN ({','.join('?' * len(ARCHIVABLE))})" if archived else ""
    cur = conn.execute(f"UPDATE runs SET archived_at=? WHERE id=? AND {cond}{status}",
                       (stamp, run_id, *(ARCHIVABLE if archived else ())))
    return cur.rowcount == 1


def cancel_requested(conn: sqlite3.Connection, run_id: int) -> bool:
    """True once a running run has been asked to stop (a cheap single-row read)."""
    row = conn.execute("SELECT cancel_requested_at FROM runs WHERE id=?", (run_id,)).fetchone()
    return bool(row and row[0])


def set_master_version(conn: sqlite3.Connection, run_id: int, vid: int) -> None:
    """The master resume version a run tailored from."""
    conn.execute("UPDATE runs SET master_version_id=? WHERE id=?", (vid, run_id))


def recover_orphans(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        "UPDATE runs SET status='failed', error='worker restarted during run',"
        " finished_at=? WHERE status='running'",
        (_now(),),
    )
    return cur.rowcount


def fail_lost(conn: sqlite3.Connection, active: list, error: str) -> int:
    """Fails every `running` run whose id is not in `active` (the runs the worker has a
    live thread for): its final write never landed, and a row left `running` blocks its
    out folder for good. Returns how many were failed."""
    active = [int(a) for a in active]
    sql = "UPDATE runs SET status='failed', error=?, finished_at=? WHERE status='running'"
    if active:
        sql += f" AND id NOT IN ({','.join('?' * len(active))})"
    cur = conn.execute(sql, (error, _now(), *active))
    return cur.rowcount


def set_worker_state(
    conn: sqlite3.Connection, state: str, run_id: Optional[int] = None, *,
    active: Optional[list] = None, limit_until: Optional[str] = None,
) -> None:
    """`active`: every run going now (defaults to [run_id] or []); run_id stays the first."""
    if active is None:
        active = [run_id] if run_id is not None else []
    active = [int(a) for a in active]
    conn.execute(
        "INSERT INTO worker_state (id, state, run_id, updated_at, active_json, limit_until)"
        " VALUES (1,?,?,?,?,?)"
        " ON CONFLICT(id) DO UPDATE SET state=excluded.state, run_id=excluded.run_id,"
        " updated_at=excluded.updated_at, active_json=excluded.active_json,"
        " limit_until=excluded.limit_until",
        (state, active[0] if active else None, _now(), json.dumps(active), limit_until),
    )


def get_worker_state(conn: sqlite3.Connection, stale_after_s: int = 60) -> dict:
    row = conn.execute("SELECT * FROM worker_state WHERE id=1").fetchone()
    if not row:
        return {"state": "offline", "run_id": None, "updated_at": None, "stale": True,
                "active": [], "limit_until": None}
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(row["updated_at"])).total_seconds()
    try:
        active = [int(a) for a in json.loads(row["active_json"] or "null")]
    except (TypeError, ValueError):
        active = None
    if active is None:  # written before active_json existed
        active = [row["run_id"]] if row["run_id"] is not None else []
    return {
        "state": row["state"],
        "run_id": row["run_id"],
        "updated_at": row["updated_at"],
        "stale": age >= stale_after_s,
        "active": active,
        "limit_until": row["limit_until"],
    }
