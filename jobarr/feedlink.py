"""Feed jobs that sit on an apply-capable board.

A job from a feed (Simplify) is stored as (ats="simplify", company, job_id), but its posting
is often on Greenhouse, Lever or Ashby, where the extension and autopilot know the job as
(board ats, board slug, board job id). This module links the two so autopilot treats the feed
job as a job of that board, with the least special-casing:

- On the first autopilot request, a board-native `jobs` row is made for the posting (or the
  existing one is reused: no duplicate application), hidden from the Jobs list (status
  "closed"; a poll of that board reopens it as a normal job).
- The feed job's runs move to the native key, so the run page, the queue, claim and report
  routes, the tracker and the Ready list work unchanged.
- A row in `feed_links` (jobhub.db) is the event: it remembers the feed key, the native key and
  the moved run ids, so `unlink` can put the runs back. Nothing is deleted.
- user_status is kept the same on both rows (jobstatus), and the Jobs list reads the native
  runs for the feed row (`fold_latest`).

Stdlib only. `db` (the feed's database layer) is imported inside functions: the worker has none.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from . import plugins

BOARDS = ("greenhouse", "lever", "ashby")
_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_ACTIVE_RUN = ("queued", "running")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS feed_links (
    feed_ats TEXT NOT NULL,
    feed_company TEXT NOT NULL,
    feed_job_id TEXT NOT NULL,
    ats TEXT NOT NULL,
    company TEXT NOT NULL,
    job_id TEXT NOT NULL,
    run_ids TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    undone_at TEXT,
    PRIMARY KEY (feed_ats, feed_company, feed_job_id)
)
"""


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def target_for(url) -> Optional[dict]:
    """{"ats", "company", "job_id"} of the board posting a link points to (the board's own
    `detect` finds the slug), or None: not on Greenhouse, Lever or Ashby, or no job id in it.
    Never opens the link."""
    if not isinstance(url, str) or not url:
        return None
    reg = plugins.current()
    for ats in BOARDS:
        loaded = reg.get(ats)
        found = plugins.call(loaded, "detect", url, default=None) if loaded is not None else None
        if not isinstance(found, dict) or not found.get("slug"):
            continue
        slug = re.escape(found["slug"])
        if ats == "greenhouse":
            m = (re.search(rf"greenhouse\.io/{slug}/jobs/(\d+)", url, re.I)
                 or re.search(r"[?&]token=(\d+)", url))
            job_id = m.group(1) if m else None
        else:
            host = "lever\\.co" if ats == "lever" else "ashbyhq\\.com"
            m = re.search(rf"{host}/{slug}/({_UUID})", url, re.I)
            job_id = m.group(1).lower() if m else None
        if job_id:
            return {"ats": ats, "company": found["slug"].lower(), "job_id": job_id}
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def link_for(conn: sqlite3.Connection, ats: str, company: str, job_id: str) -> Optional[dict]:
    """The active link where this key is the feed job or its native twin, else None."""
    ensure_table(conn)
    row = conn.execute(
        "SELECT * FROM feed_links WHERE undone_at IS NULL AND"
        " ((feed_ats=? AND feed_company=? AND feed_job_id=?) OR (ats=? AND company=? AND job_id=?))",
        (ats, company, job_id, ats, company, job_id)).fetchone()
    return dict(row) if row else None


def keys_of(link: dict) -> tuple[tuple, tuple]:
    """((feed ats, company, job id), (native ats, company, job id))."""
    return ((link["feed_ats"], link["feed_company"], link["feed_job_id"]),
            (link["ats"], link["company"], link["job_id"]))


def link(cfg, conn: sqlite3.Connection, feed: dict, target: dict) -> dict:
    """Links the stored feed job to `target`'s native row: makes the row when missing (reuses it
    when there), records the event and moves the feed job's finished runs to the native key.
    Safe to repeat. Returns the link row."""
    from . import db  # lazy: the worker image has no jobwatch

    wconn = db.write_conn(cfg.db_path)
    try:
        wconn.execute(
            "INSERT OR IGNORE INTO jobs (ats, company, company_name, job_id, title, location, url,"
            " posted_at, raw, first_seen, last_seen, status, notified)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,'closed',1)",
            (target["ats"], target["company"], feed["company_name"], target["job_id"],
             feed["title"], feed.get("location") or "", feed["url"], feed.get("posted_at") or "",
             json.dumps(feed["raw"]) if isinstance(feed.get("raw"), dict) else (feed.get("raw") or ""),
             feed["first_seen"], feed["last_seen"]))
        wconn.commit()
    finally:
        wconn.close()
    fkey = (feed["ats"], feed["company"], feed["job_id"])
    ensure_table(conn)
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO feed_links (feed_ats, feed_company, feed_job_id, ats, company, job_id,"
            " created_at) VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(feed_ats, feed_company, feed_job_id) DO UPDATE SET"
            " ats=excluded.ats, company=excluded.company, job_id=excluded.job_id, undone_at=NULL",
            (*fkey, target["ats"], target["company"], target["job_id"], _now()))
        _move_runs(conn, fkey, (target["ats"], target["company"], target["job_id"]))
        row = conn.execute("SELECT * FROM feed_links WHERE feed_ats=? AND feed_company=?"
                           " AND feed_job_id=?", fkey).fetchone()
        if own:
            conn.execute("COMMIT")
        return dict(row)
    except BaseException:
        if own and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _move_runs(conn: sqlite3.Connection, src: tuple, dst: tuple) -> list[int]:
    """Moves the runs under `src` (not queued or running ones: those finish where they are
    and move on the next sync) to `dst`, remembering their ids on the feed link."""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM runs WHERE job_ats=? AND job_company=? AND job_id=?"
        " AND status NOT IN ('queued','running')", src)]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    conn.execute(f"UPDATE runs SET job_ats=?, job_company=?, job_id=? WHERE id IN ({marks})",
                 (*dst, *ids))
    prev = conn.execute("SELECT run_ids FROM feed_links WHERE feed_ats=? AND feed_company=?"
                        " AND feed_job_id=?", src).fetchone()
    old = json.loads(prev[0]) if prev and prev[0] else []
    conn.execute("UPDATE feed_links SET run_ids=? WHERE feed_ats=? AND feed_company=?"
                 " AND feed_job_id=?", (json.dumps(old + ids), *src))
    return ids


def sync_runs(conn: sqlite3.Connection) -> None:
    """Moves runs made on a linked feed job since the link (a new Tailor) to the native key."""
    ensure_table(conn)
    for row in conn.execute("SELECT * FROM feed_links WHERE undone_at IS NULL").fetchall():
        fkey, nkey = keys_of(dict(row))
        if conn.execute("SELECT 1 FROM runs WHERE job_ats=? AND job_company=? AND job_id=?"
                        " AND status NOT IN ('queued','running') LIMIT 1", fkey).fetchone():
            own = not conn.in_transaction
            if own:
                conn.execute("BEGIN IMMEDIATE")
            try:
                _move_runs(conn, fkey, nkey)
                if own:
                    conn.execute("COMMIT")
            except BaseException:
                if own and conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise


def unlink(conn: sqlite3.Connection, feed_key: tuple) -> bool:
    """Undo: the runs that were moved go back to the feed job and the link ends. The native
    row stays (hidden); autopilot rows are left as they are. False when there is no link."""
    ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM feed_links WHERE undone_at IS NULL AND feed_ats=?"
                           " AND feed_company=? AND feed_job_id=?", feed_key).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return False
        ids = json.loads(row["run_ids"] or "[]")
        if ids:
            marks = ",".join("?" * len(ids))
            conn.execute(f"UPDATE runs SET job_ats=?, job_company=?, job_id=? WHERE id IN ({marks})"
                         " AND job_ats=? AND job_company=? AND job_id=?",
                         (*feed_key, *ids, row["ats"], row["company"], row["job_id"]))
        conn.execute("UPDATE feed_links SET undone_at=? WHERE feed_ats=? AND feed_company=?"
                     " AND feed_job_id=?", (_now(), *feed_key))
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def fold_latest(conn: sqlite3.Connection, latest: dict) -> dict:
    """The Jobs list's latest-run map with each linked feed job showing its native runs."""
    ensure_table(conn)
    for row in conn.execute("SELECT * FROM feed_links WHERE undone_at IS NULL").fetchall():
        fkey, nkey = keys_of(dict(row))
        if nkey in latest and (fkey not in latest or latest[fkey]["id"] < latest[nkey]["id"]):
            latest[fkey] = latest[nkey]
    return latest
