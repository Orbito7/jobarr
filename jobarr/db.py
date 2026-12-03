"""Jobarr's thin DB layer over the feed's SQLite database.

We reuse `jobwatch.db` for connections (it owns the schema and enables WAL) and
only add the one additive column the dashboard needs: `user_status`. Job
listing uses a read-only connection; the only writes are `user_status` updates.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from jobarr.feed import db as jw_db

# ''=untouched, plus interested / applied / ignored.
USER_STATUS_VALUES = ("", "interested", "applied", "ignored")

_MIGRATION_SQL = "ALTER TABLE jobs ADD COLUMN user_status TEXT NOT NULL DEFAULT ''"


def _has_user_status(conn: sqlite3.Connection) -> bool:
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
    return "user_status" in cols


def migrate(db_path: str) -> bool:
    """Add the `user_status` column if missing. Idempotent — safe to run on
    every startup. Returns True if it added the column, False if already there.

    Uses jobwatch's own connect(), which creates the jobs table if the DB is
    brand new, so this also works against an empty database.
    """
    conn = jw_db.connect(db_path)
    try:
        if _has_user_status(conn):
            return False
        conn.execute(_MIGRATION_SQL)
        conn.commit()
        return True
    finally:
        conn.close()


def write_conn(db_path: str) -> sqlite3.Connection:
    """A writable connection (WAL enabled by jobwatch.db.connect)."""
    return jw_db.connect(db_path)


def read_conn(db_path: str) -> sqlite3.Connection:
    """A read-only connection for listing. Falls back to read-write if the
    platform refuses a read-only handle on a WAL database (can happen when no
    writer is holding the shared-memory index open)."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        # Touch the table to force any WAL-index init to happen now, so we can
        # fall back cleanly rather than failing mid-request.
        conn.execute("SELECT 1 FROM jobs LIMIT 1")
        return conn
    except sqlite3.OperationalError:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn


def get_jobs(conn: sqlite3.Connection, status: Optional[str] = None) -> list[sqlite3.Row]:
    """All jobs (optionally by active/closed), newest first. Reuses jobwatch's
    query so ordering matches the CLI."""
    return jw_db.get_jobs(conn, status=status)


def get_job(
    conn: sqlite3.Connection, ats: str, company: str, job_id: str
) -> Optional[sqlite3.Row]:
    cur = conn.execute(
        "SELECT * FROM jobs WHERE ats=? AND company=? AND job_id=?",
        (ats, company, job_id),
    )
    return cur.fetchone()


def distinct_company_names(conn: sqlite3.Connection) -> list[str]:
    cur = conn.execute(
        "SELECT DISTINCT company_name FROM jobs ORDER BY company_name COLLATE NOCASE"
    )
    return [r["company_name"] for r in cur.fetchall() if r["company_name"]]


def update_user_status(
    db_path: str, ats: str, company: str, job_id: str, value: str
) -> None:
    if value not in USER_STATUS_VALUES:
        raise ValueError(f"invalid user_status {value!r}")
    conn = write_conn(db_path)
    try:
        conn.execute(
            "UPDATE jobs SET user_status=? WHERE ats=? AND company=? AND job_id=?",
            (value, ats, company, job_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_interested_jobs(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Starred jobs, newest first (the candidates for the Saved tab)."""
    cur = conn.execute(
        "SELECT * FROM jobs WHERE user_status='interested' ORDER BY first_seen DESC"
    )
    return cur.fetchall()


def set_user_status_if_untouched(
    db_path: str, ats: str, company: str, job_id: str, value: str
) -> bool:
    """Set user_status only if it is currently '' (untouched). Used by Tailor
    and to save no-JD jobs on Prepare.
    Returns True if it changed the row."""
    conn = write_conn(db_path)
    try:
        cur = conn.execute(
            "UPDATE jobs SET user_status=? "
            "WHERE ats=? AND company=? AND job_id=? AND user_status=''",
            (value, ats, company, job_id),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()
