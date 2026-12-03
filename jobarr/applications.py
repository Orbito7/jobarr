"""Applications: the tracker, one row per posting, in the runs DB.

Every write is keyed (`posting_key`, the jobwatch identity `ats/company/job_id`,
or the posting URL) or by row id, inside one transaction. Every status change is
an `application_events` row, which backs Undo and later stats. Nothing is
hard-deleted: rows are archived. Stdlib only, so the worker can import it.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
import sqlite3
from typing import Optional

from . import runs
from .slug import slugify

STATUSES = ("", "prepared", "applied", "OA", "interview", "offer", "rejected",
            "ghosted", "withdrew", "declined", "closed")
SENT = ("applied", "OA", "interview", "offer", "rejected", "ghosted", "withdrew", "declined",
        "closed")
HEARD = ("OA", "interview", "offer", "rejected", "declined")
# A posting can close before the user applies, so `closed` does not stamp applied_at.
STAMPS_APPLIED = tuple(s for s in SENT if s != "closed")
_BEFORE = ("", "prepared")
# A row that was already sent is only taken over by a posting with the same company and
# role if it was applied this recently. Older ones are an earlier hiring cycle's application.
ADOPT_SENT_DAYS = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY, company TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '', posting_key TEXT, posting_url TEXT,
  status TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', fit_notes TEXT NOT NULL DEFAULT '',
  run_id INTEGER, created_at TEXT NOT NULL, applied_at TEXT, status_changed_at TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0, import_ref TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS applications_key ON applications(posting_key)
  WHERE posting_key IS NOT NULL AND archived = 0;
CREATE TABLE IF NOT EXISTS application_events (
  id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL, from_status TEXT NOT NULL,
  to_status TEXT NOT NULL, prev_applied_at TEXT, created_row INTEGER NOT NULL DEFAULT 0,
  via TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS application_events_app ON application_events(application_id);
"""


class AppError(ValueError):
    """A bad status, a missing row, or an undo that would clobber a newer change.
    The message is shown as-is."""


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)


def job_key(ats: str, company: str, job_id: str) -> str:
    return f"{ats}/{company}/{job_id}"


def _row(r: Optional[sqlite3.Row]) -> Optional[dict]:
    return dict(r) if r is not None else None


def _get(conn, app_id: int) -> Optional[dict]:
    return _row(conn.execute("SELECT * FROM applications WHERE id=?", (app_id,)).fetchone())


def _find(conn, posting_key: str) -> Optional[dict]:
    return _row(conn.execute(
        "SELECT * FROM applications WHERE posting_key=? AND archived=0", (posting_key,)).fetchone())


def get(conn: sqlite3.Connection, app_id: int) -> Optional[dict]:
    ensure_table(conn)
    return _get(conn, app_id)


def find(conn: sqlite3.Connection, posting_key: str) -> Optional[dict]:
    ensure_table(conn)
    return _find(conn, posting_key)


def _same(a: str, b: str) -> bool:
    return bool(a and b) and slugify(a) == slugify(b)


def _applied_recently(applied_at: object) -> bool:
    try:
        when = datetime.fromisoformat(str(applied_at))
    except (TypeError, ValueError):
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - when <= timedelta(days=ADOPT_SENT_DAYS)


def _adoptable(row) -> bool:
    """Blank and prepared rows always; a sent row only when applied recently."""
    return row["status"] in _BEFORE or _applied_recently(row["applied_at"])


def _locate(conn, posting_key: Optional[str], company: str, role: str) -> Optional[dict]:
    """The row for this posting: by key, else (for a jobwatch key) the one unlinked or
    URL-keyed row with exactly this company and role, which then takes the key. A row
    that was already sent is only taken when applied in the last ADOPT_SENT_DAYS days."""
    if not posting_key:
        return None
    row = _find(conn, posting_key)
    if row is not None or posting_key.startswith("http"):
        return row
    hits = [dict(r) for r in conn.execute(
        "SELECT * FROM applications WHERE archived=0 AND (posting_key IS NULL OR posting_key LIKE 'http%')")
        if _same(r["company"], company) and _same(r["role"], role) and _adoptable(r)]
    if len(hits) != 1:
        return None
    conn.execute("UPDATE applications SET posting_key=? WHERE id=?", (posting_key, hits[0]["id"]))
    hits[0]["posting_key"] = posting_key
    return hits[0]


def _event(conn, app_id: int, from_s: str, to_s: str, prev_applied_at: Optional[str],
           via: str, created_row: bool = False, at: Optional[str] = None) -> int:
    cur = conn.execute(
        "INSERT INTO application_events (application_id, from_status, to_status, prev_applied_at,"
        " created_row, via, at) VALUES (?,?,?,?,?,?,?)",
        (app_id, from_s, to_s, prev_applied_at, int(created_row), via, at or runs._now()))
    return int(cur.lastrowid)


def _insert(conn, *, posting_key, company, role, source, posting_url, status, via,
            fit_notes="", notes="", run_id=None, created_at=None, applied_at=None,
            import_ref=None) -> int:
    now = runs._now()
    created_at = created_at or now
    if status in STAMPS_APPLIED and applied_at is None:
        applied_at = now
    cur = conn.execute(
        "INSERT INTO applications (company, role, source, posting_key, posting_url, status, notes,"
        " fit_notes, run_id, created_at, applied_at, status_changed_at, import_ref)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (company or "", role or "", source or "", posting_key, posting_url, status, notes or "",
         fit_notes or "", run_id, created_at, applied_at, created_at, import_ref))
    app_id = int(cur.lastrowid)
    _event(conn, app_id, "", status, None, via, created_row=True, at=created_at)
    return app_id


def record_prepared(conn: sqlite3.Connection, *, posting_key: Optional[str], company: str, role: str,
                    source: str, posting_url: Optional[str], fit_notes: str,
                    run_id: Optional[int]) -> int:
    """A finished tailoring run. Re-runs update the same row; a sent row keeps its
    status and only takes the new fit notes and run id. `notes` is never touched."""
    ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _locate(conn, posting_key, company, role)
        if row is None:
            app_id = _insert(conn, posting_key=posting_key, company=company, role=role,
                             source=source, posting_url=posting_url, status="prepared",
                             via="run", fit_notes=fit_notes, run_id=run_id)
        elif row["status"] in _BEFORE:
            app_id = row["id"]
            now = runs._now()
            conn.execute(
                "UPDATE applications SET company=?, role=?, source=?, posting_url=?, fit_notes=?,"
                " run_id=?, status='prepared', status_changed_at=? WHERE id=?",
                (company or row["company"], role or row["role"], source or row["source"],
                 posting_url or row["posting_url"], fit_notes or "", run_id,
                 now if row["status"] != "prepared" else row["status_changed_at"], app_id))
            if row["status"] != "prepared":
                _event(conn, app_id, row["status"], "prepared", row["applied_at"], "run", at=now)
        else:
            app_id = row["id"]
            conn.execute("UPDATE applications SET fit_notes=?, run_id=? WHERE id=?",
                         (fit_notes or "", run_id, app_id))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return app_id


def record_applied(conn: sqlite3.Connection, *, posting_key: Optional[str], company: str, role: str,
                   source: str, posting_url: Optional[str], via: str,
                   at: Optional[str] = None) -> int:
    """The posting was sent (Mark applied, autopilot, I applied myself, backfill).
    Advances a blank/prepared row, leaves a sent row alone, or creates one."""
    ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _locate(conn, posting_key, company, role)
        if row is None:
            app_id = _insert(conn, posting_key=posting_key, company=company, role=role,
                             source=source, posting_url=posting_url, status="applied", via=via,
                             applied_at=at or runs._now(), created_at=at)
        else:
            app_id = row["id"]
            if row["status"] in _BEFORE or (row["status"] == "closed" and row["applied_at"] is None):
                when = at or runs._now()
                conn.execute(
                    "UPDATE applications SET status='applied', applied_at=coalesce(applied_at, ?),"
                    " status_changed_at=? WHERE id=?", (when, runs._now(), app_id))
                _event(conn, app_id, row["status"], "applied", row["applied_at"], via)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return app_id


def _latest_event(conn, app_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM application_events WHERE application_id=? ORDER BY id DESC LIMIT 1",
        (app_id,)).fetchone()


def set_status(conn: sqlite3.Connection, app_id: int, status: str, via: str) -> Optional[int]:
    """Sets a row's status by id. Returns the new event id, or None when the status
    didn't change (so there's nothing of this call's to undo). `applied_at` is set the
    first time a row is sent and never cleared here."""
    if status not in STATUSES:
        raise AppError(f"Unknown status: {status}")
    ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _get(conn, app_id)
        if row is None or row["archived"]:
            raise AppError("That application no longer exists.")
        if row["status"] == status:
            conn.execute("COMMIT")
            return None
        now = runs._now()
        applied_at = row["applied_at"] or (now if status in STAMPS_APPLIED else None)
        conn.execute("UPDATE applications SET status=?, applied_at=?, status_changed_at=? WHERE id=?",
                     (status, applied_at, now, app_id))
        ev_id = _event(conn, app_id, row["status"], status, row["applied_at"], via, at=now)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return ev_id


def set_notes(conn: sqlite3.Connection, app_id: int, notes: str) -> None:
    ensure_table(conn)
    cur = conn.execute("UPDATE applications SET notes=? WHERE id=? AND archived=0", (notes, app_id))
    if cur.rowcount == 0:
        raise AppError("That application no longer exists.")


def _undo_locked(conn, ev: sqlite3.Row) -> None:
    app_id = ev["application_id"]
    latest = _latest_event(conn, app_id)
    if latest is None or latest["id"] != ev["id"] or ev["via"] == "undo":
        raise AppError("That row changed since; undo from the Tracker.")
    now = runs._now()
    if ev["via"] == "remove":
        row = _get(conn, app_id)
        if row["posting_key"] and _find(conn, row["posting_key"]) is not None:
            raise AppError("That posting is already back in the Tracker, so this row can't come back.")
        conn.execute("UPDATE applications SET archived=0 WHERE id=?", (app_id,))
    elif ev["created_row"]:
        conn.execute("UPDATE applications SET archived=1, status_changed_at=? WHERE id=?", (now, app_id))
    else:
        conn.execute("UPDATE applications SET status=?, applied_at=?, status_changed_at=? WHERE id=?",
                     (ev["from_status"], ev["prev_applied_at"], now, app_id))
    _event(conn, app_id, ev["to_status"], ev["from_status"], ev["prev_applied_at"], "undo", at=now)


def remove(conn: sqlite3.Connection, app_id: int, via: str) -> int:
    """Takes a row out of the Tracker (archived, never deleted) and returns the event
    id, so Undo can bring it back."""
    ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _get(conn, app_id)
        if row is None or row["archived"]:
            raise AppError("That application no longer exists.")
        conn.execute("UPDATE applications SET archived=1 WHERE id=?", (app_id,))
        ev_id = _event(conn, app_id, row["status"], row["status"], row["applied_at"], "remove")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return ev_id


def undo(conn: sqlite3.Connection, event_id: int) -> dict:
    """Reverts one status change, only if it is still the row's latest. A change that
    created the row archives it."""
    ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        ev = conn.execute("SELECT * FROM application_events WHERE id=?", (event_id,)).fetchone()
        if ev is None:
            raise AppError("Nothing to undo.")
        _undo_locked(conn, ev)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return get(conn, ev["application_id"])


def unmark_applied(conn: sqlite3.Connection, posting_key: str) -> bool:
    """Mark applied was taken back. Reverts the mark if nothing has happened since."""
    ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _find(conn, posting_key)
        ev = _latest_event(conn, row["id"]) if row else None
        ok = bool(row and row["status"] == "applied" and ev is not None
                  and ev["to_status"] == "applied" and ev["via"] in ("mark_applied", "autopilot"))
        if ok:
            _undo_locked(conn, ev)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return ok


def list_apps(conn: sqlite3.Connection, status: Optional[str] = None) -> list[dict]:
    ensure_table(conn)
    sql, args = "SELECT * FROM applications WHERE archived=0", []
    if status is not None:
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY created_at DESC, id DESC"
    return [dict(r) for r in conn.execute(sql, args)]


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search(conn: sqlite3.Connection, term: str, limit: int = 20) -> list[dict]:
    """Sent rows whose company or role contains `term` (case-insensitive, literal),
    oldest application first."""
    term = (term or "").strip()
    if not term:
        return []
    ensure_table(conn)
    like = _like(term)
    marks = ",".join("?" * len(SENT))
    return [dict(r) for r in conn.execute(
        f"SELECT * FROM applications WHERE archived=0 AND status IN ({marks})"
        " AND applied_at IS NOT NULL AND (company LIKE ? ESCAPE '\\' OR role LIKE ? ESCAPE '\\')"
        " ORDER BY applied_at, id LIMIT ?", (*SENT, like, like, limit))]


EXPORT_COLUMNS = ("id", "created_at", "applied_at", "company", "role", "source", "posting_key",
                  "posting_url", "status", "notes", "fit_notes")


def export_csv(conn: sqlite3.Connection) -> str:
    ensure_table(conn)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(EXPORT_COLUMNS)
    for r in conn.execute(f"SELECT {', '.join(EXPORT_COLUMNS)} FROM applications WHERE archived=0"
                          " ORDER BY created_at, id"):
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue()
