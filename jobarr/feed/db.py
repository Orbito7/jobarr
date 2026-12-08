"""Single owner of all SQLite access."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Iterable, Optional

from .models import Job


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    ats          TEXT NOT NULL,
    company      TEXT NOT NULL,
    company_name TEXT NOT NULL,
    job_id       TEXT NOT NULL,
    title        TEXT NOT NULL,
    location     TEXT NOT NULL DEFAULT '',
    url          TEXT NOT NULL,
    posted_at    TEXT NOT NULL DEFAULT '',
    raw          TEXT NOT NULL DEFAULT '',
    first_seen   TEXT NOT NULL,
    last_seen    TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'active',
    notified     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ats, company, job_id)
);
CREATE TABLE IF NOT EXISTS plugin_state (
    key        TEXT PRIMARY KEY,
    enabled    INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL lets a second process (e.g. the Jobarr dashboard) read while the
    # poller writes. Backward compatible; a no-op for :memory: databases.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def disabled_plugins(conn: sqlite3.Connection) -> set[str]:
    """Keys of the plug-ins turned off. A plug-in with no row is on."""
    return {r[0] for r in conn.execute("SELECT key FROM plugin_state WHERE enabled = 0")}


def set_plugin_enabled(conn: sqlite3.Connection, key: str, enabled: bool) -> None:
    """Turn a plug-in on or off (an upsert in one transaction)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO plugin_state (key, enabled, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET enabled = excluded.enabled,"
            " updated_at = excluded.updated_at",
            (key, 1 if enabled else 0, _now()))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def upsert_jobs(conn: sqlite3.Connection, jobs: Iterable[Job]) -> tuple[int, int]:
    """Insert new jobs; on conflict, refresh mutable fields and last_seen.

    Returns (inserted_count, updated_count).
    """
    now = _now()
    inserted = 0
    updated = 0
    for job in jobs:
        cur = conn.execute(
            "SELECT 1 FROM jobs WHERE ats=? AND company=? AND job_id=?",
            (job.ats, job.company, job.job_id),
        )
        exists = cur.fetchone() is not None
        if exists:
            conn.execute(
                """
                UPDATE jobs
                   SET last_seen = ?,
                       title     = ?,
                       location  = ?,
                       url       = ?,
                       status    = 'active'
                 WHERE ats = ? AND company = ? AND job_id = ?
                """,
                (
                    now,
                    job.title,
                    job.location,
                    job.url,
                    job.ats,
                    job.company,
                    job.job_id,
                ),
            )
            updated += 1
        else:
            conn.execute(
                """
                INSERT INTO jobs (
                    ats, company, company_name, job_id, title, location,
                    url, posted_at, raw, first_seen, last_seen, status, notified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0)
                """,
                (
                    job.ats,
                    job.company,
                    job.company_name,
                    job.job_id,
                    job.title,
                    job.location,
                    job.url,
                    job.posted_at,
                    job.raw,
                    now,
                    now,
                ),
            )
            inserted += 1
    conn.commit()
    return inserted, updated


def mark_closed(
    conn: sqlite3.Connection,
    ats: str,
    company: str,
    active_job_ids: Iterable[str],
) -> int:
    """Mark jobs closed if they weren't in the most recent fetch."""
    active = list(active_job_ids)
    if not active:
        cur = conn.execute(
            """
            UPDATE jobs
               SET status = 'closed'
             WHERE ats = ? AND company = ? AND status = 'active'
            """,
            (ats, company),
        )
        conn.commit()
        return cur.rowcount
    placeholders = ",".join("?" for _ in active)
    params: list[object] = [ats, company]
    params.extend(active)
    sql = f"""
        UPDATE jobs
           SET status = 'closed'
         WHERE ats = ?
           AND company = ?
           AND status = 'active'
           AND job_id NOT IN ({placeholders})
    """
    cur = conn.execute(sql, params)
    conn.commit()
    return cur.rowcount


def close_unseen(
    conn: sqlite3.Connection, ats: str, seen: Iterable[tuple[str, str]]
) -> int:
    """Close every active row of `ats` whose (company, job_id) is not in `seen`.

    For feeds, where the company slugs come from the feed itself, so a
    company that drops out of the feed would never be closed per company.
    The keys go through a temp table because a feed has more keys than
    SQLite allows as query parameters.
    """
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS seen_keys ("
        " company TEXT NOT NULL, job_id TEXT NOT NULL,"
        " PRIMARY KEY (company, job_id))"
    )
    conn.execute("DELETE FROM seen_keys")
    conn.executemany(
        "INSERT OR IGNORE INTO seen_keys (company, job_id) VALUES (?, ?)", list(seen)
    )
    cur = conn.execute(
        """
        UPDATE jobs
           SET status = 'closed'
         WHERE ats = ?
           AND status = 'active'
           AND NOT EXISTS (
               SELECT 1 FROM seen_keys s
                WHERE s.company = jobs.company AND s.job_id = jobs.job_id
           )
        """,
        (ats,),
    )
    closed = cur.rowcount
    conn.execute("DELETE FROM seen_keys")
    conn.commit()
    return closed


def active_summary(conn: sqlite3.Connection, ats: str, company: str) -> tuple[int, str]:
    """(number of active rows, newest last_seen among them) for one company."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS n, MAX(last_seen) AS newest
          FROM jobs
         WHERE ats = ? AND company = ? AND status = 'active'
        """,
        (ats, company),
    ).fetchone()
    return int(row["n"] or 0), row["newest"] or ""


def update_raw(
    conn: sqlite3.Connection, ats: str, company: str, job_id: str, raw: str
) -> None:
    """Overwrite the stored `raw` JSON for one job (additive enrichment only)."""
    conn.execute(
        "UPDATE jobs SET raw = ? WHERE ats=? AND company=? AND job_id=?",
        (raw, ats, company, job_id),
    )
    conn.commit()


def get_jobs(conn: sqlite3.Connection, status: Optional[str] = None) -> list[sqlite3.Row]:
    if status is None or status == "all":
        cur = conn.execute("SELECT * FROM jobs ORDER BY first_seen DESC")
    else:
        cur = conn.execute(
            "SELECT * FROM jobs WHERE status = ? ORDER BY first_seen DESC",
            (status,),
        )
    return cur.fetchall()


def get_unnotified(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    cur = conn.execute(
        """
        SELECT * FROM jobs
         WHERE notified = 0 AND status = 'active'
         ORDER BY first_seen ASC
        """
    )
    return cur.fetchall()


def mark_notified(
    conn: sqlite3.Connection, keys: Iterable[tuple[str, str, str]]
) -> None:
    for ats, company, job_id in keys:
        conn.execute(
            "UPDATE jobs SET notified = 1 WHERE ats=? AND company=? AND job_id=?",
            (ats, company, job_id),
        )
    conn.commit()


def company_counts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    cur = conn.execute(
        """
        SELECT company_name,
               ats,
               COUNT(*)                                 AS total,
               SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active,
               SUM(CASE WHEN status='closed' THEN 1 ELSE 0 END) AS closed,
               MAX(last_seen)                            AS last_seen
          FROM jobs
         GROUP BY ats, company_name
         ORDER BY company_name
        """
    )
    return cur.fetchall()


def stats(conn: sqlite3.Connection) -> dict:
    def scalar(sql: str, args: tuple = ()) -> int:
        cur = conn.execute(sql, args)
        row = cur.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    return {
        "total": scalar("SELECT COUNT(*) FROM jobs"),
        "active": scalar("SELECT COUNT(*) FROM jobs WHERE status='active'"),
        "closed": scalar("SELECT COUNT(*) FROM jobs WHERE status='closed'"),
        "unnotified": scalar(
            "SELECT COUNT(*) FROM jobs WHERE notified=0 AND status='active'"
        ),
    }
