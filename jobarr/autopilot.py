"""Autopilot queue: every Send also means "apply when ready".

One row per sent job in jobhub.db, keyed by (source, job_id): a job id is unique only
within its source (the adapter's key), so two sources never share a row. The extension's
autopilot asks for the next job of a source that is ready with no open questions; jobs
with open questions wait under "Needs answers" until a revise run answers them; skipped
jobs never apply.

Statuses:
- pending: autopilot may apply it (after `retry_at`, if set);
- applied: done, for good;
- cancelled: the user cancelled (in the job site or Jobarr); only a new Send re-queues it;
- held_up: a problem specific to this job that won't fix itself.
  Never retried automatically: Try again, Remove, I applied myself or a new Send changes
  it. `held_step` says where autopilot stopped;
- failed: failed MAX_ATTEMPTS times; only a new Send re-queues it.

Reports that withdraw a request (cancelled, handed_off, a final failure) may carry the
`requested_at` the extension knew; one older than the row's current request (a new Send since)
is ignored.

Stdlib only (the worker has no Flask or jobwatch). Items returned for screens carry
`source`, `job_id`, `posting_id` (the same value; the extension still reads it), `company`
and `ref` (from the adapter's `describe`, when a registry is passed).
"""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from . import plugins, runs
from .jobstate import job_state

RETRY_AFTER = timedelta(minutes=30)
MAX_ATTEMPTS = 2
STATUSES = ("pending", "applied", "cancelled", "held_up", "failed")
WARNINGS_REASON = "Check found problems"
UNMARKED_REASON = "Un-marked applied in Jobarr"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS autopilot (
    source TEXT NOT NULL,
    job_id TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','applied','cancelled','held_up','failed')),
    updated_at TEXT NOT NULL,
    last_error TEXT,
    retry_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    held_step TEXT,
    PRIMARY KEY (source, job_id)
)
"""
# columns an imported row may carry besides its key
_IMPORT_COLS = ("requested_at", "status", "updated_at", "last_error", "retry_at",
                "attempts", "held_step")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def _get_job(cfg, source: str, job_id: str) -> Optional[dict]:
    from .plugin_api import get_job  # stdlib; lazy only because plugin_api imports us lazily
    return get_job(cfg, source, job_id)


def _ref(registry, source: str, stored) -> Optional[str]:
    """The adapter's short reference for a stored job (None without a registry or adapter)."""
    loaded = registry.get(source) if registry is not None and stored is not None else None
    if loaded is None:
        return None
    try:
        described = plugins.call(loaded, "describe", stored, default={}) or {}
    except Exception:  # noqa: BLE001 - a bad describe must not stop the queue
        return None
    ref = described.get("ref") if isinstance(described, dict) else None
    return str(ref) if ref else None


def request_apply(conn: sqlite3.Connection, source: str, job_id: str) -> str:
    """A Send: pending again with a fresh attempt count; an applied row stays applied."""
    ensure_table(conn)
    now = _iso(_now())
    conn.execute(
        "INSERT INTO autopilot (source, job_id, requested_at, status, updated_at)"
        " VALUES (?,?,?,'pending',?)"
        " ON CONFLICT(source, job_id) DO UPDATE SET"
        "  status = CASE WHEN status='applied' THEN 'applied' ELSE 'pending' END,"
        "  requested_at = CASE WHEN status='applied' THEN requested_at ELSE excluded.requested_at END,"
        "  last_error = CASE WHEN status='applied' THEN last_error ELSE NULL END,"
        "  retry_at = CASE WHEN status='applied' THEN retry_at ELSE NULL END,"
        "  attempts = CASE WHEN status='applied' THEN attempts ELSE 0 END,"
        "  held_step = CASE WHEN status='applied' THEN held_step ELSE NULL END,"
        "  updated_at = excluded.updated_at",
        (source, job_id, now, now),
    )
    r = conn.execute("SELECT requested_at FROM autopilot WHERE source=? AND job_id=?",
                     (source, job_id)).fetchone()
    return r[0] if r else now


def get_row(conn: sqlite3.Connection, source: str, job_id: str):
    ensure_table(conn)
    r = conn.execute("SELECT * FROM autopilot WHERE source=? AND job_id=?",
                     (source, job_id)).fetchone()
    return dict(r) if r else None


def statuses(conn: sqlite3.Connection, source: str) -> dict:
    """{job_id: status} for one source."""
    ensure_table(conn)
    return {r["job_id"]: r["status"] for r in conn.execute(
        "SELECT job_id, status FROM autopilot WHERE source=?", (source,))}


def rows(conn: sqlite3.Connection) -> dict:
    """{(source, job_id): full row} for every job autopilot has been asked about."""
    ensure_table(conn)
    return {(r["source"], r["job_id"]): dict(r) for r in conn.execute("SELECT * FROM autopilot")}


def set_applied(conn: sqlite3.Connection, source: str, job_id: str) -> None:
    ensure_table(conn)
    now = _iso(_now())
    conn.execute(
        "INSERT INTO autopilot (source, job_id, requested_at, status, updated_at)"
        " VALUES (?,?,?,'applied',?)"
        " ON CONFLICT(source, job_id) DO UPDATE SET status='applied', last_error=NULL,"
        "  retry_at=NULL, updated_at=excluded.updated_at",
        (source, job_id, now, now),
    )


def set_failed(conn: sqlite3.Connection, source: str, job_id: str, error: str,
               final: bool = False) -> bool:
    """One failed attempt on a pending row: retried after RETRY_AFTER, until MAX_ATTEMPTS
    makes it `failed`. A `final` failure (after the package was saved: the user may finish by
    hand) is held up. False if there's no pending row."""
    if final:
        return set_held_up(conn, source, job_id, error, None)
    ensure_table(conn)
    now = _now()
    cur = conn.execute(
        "UPDATE autopilot SET last_error=?, retry_at=?, updated_at=?, attempts=attempts+1,"
        " status = CASE WHEN ? OR attempts+1 >= ? THEN 'failed' ELSE 'pending' END"
        " WHERE source=? AND job_id=? AND status='pending'",
        (error[:500], _iso(now + RETRY_AFTER), _iso(now), 0, MAX_ATTEMPTS, source, job_id),
    )
    return cur.rowcount > 0


def stale(row, requested_at) -> bool:
    """A withdrawing report stamped with an older request than the row's current one."""
    return bool(row and isinstance(requested_at, str) and requested_at
                and row.get("requested_at") and requested_at < row["requested_at"])


def set_held_up(conn: sqlite3.Connection, source: str, job_id: str, error: str,
                step: Optional[str]) -> bool:
    """A problem specific to this job that won't fix itself: set aside until the user acts."""
    ensure_table(conn)
    cur = conn.execute(
        "UPDATE autopilot SET status='held_up', last_error=?, held_step=?, updated_at=?"
        " WHERE source=? AND job_id=? AND status IN ('pending','failed')",
        (error[:500], step, _iso(_now()), source, job_id),
    )
    return cur.rowcount > 0


def set_cancelled(conn: sqlite3.Connection, source: str, job_id: str) -> bool:
    """Withdraws the request (any status but applied). False if there's no such row."""
    ensure_table(conn)
    cur = conn.execute(
        "UPDATE autopilot SET status='cancelled', updated_at=?"
        " WHERE source=? AND job_id=? AND status!='applied'",
        (_iso(_now()), source, job_id),
    )
    return cur.rowcount > 0


def release_applied(conn: sqlite3.Connection, source: str, job_id: str) -> bool:
    """The user took "applied" back in jobhub: the applied row becomes cancelled, so the
    job is theirs to apply to (Ready to apply) and a new Send or Apply now can queue it.
    Never queues it by itself. The only writer that moves a row out of `applied`.
    False if there's no applied row."""
    ensure_table(conn)
    cur = conn.execute(
        "UPDATE autopilot SET status='cancelled', last_error=?, retry_at=NULL,"
        " held_step=NULL, updated_at=? WHERE source=? AND job_id=? AND status='applied'",
        (UNMARKED_REASON, _iso(_now()), source, job_id),
    )
    return cur.rowcount > 0


def requeue(conn: sqlite3.Connection, source: str, job_id: str) -> str | None:
    """The user's "Apply now" / "Re-queue": pending again with a fresh request and attempt
    count. None when there's no row or it's applied (applied is for good)."""
    ensure_table(conn)
    now = _iso(_now())
    cur = conn.execute(
        "UPDATE autopilot SET status='pending', attempts=0, retry_at=NULL, last_error=NULL,"
        " held_step=NULL,"
        " requested_at=?, updated_at=? WHERE source=? AND job_id=? AND status!='applied'",
        (now, now, source, job_id))
    return now if cur.rowcount > 0 else None


def import_rows(conn: sqlite3.Connection, source: str, rows: Iterable[dict]) -> int:
    """Rows from an adapter's older table (its columns, keyed by `posting_id` or `job_id`),
    inserted under `source` unless that (source, job_id) is already queued. Returns how
    many were inserted. Runs in the caller's transaction."""
    ensure_table(conn)
    n = 0
    for row in rows:
        job_id = row.get("job_id", row.get("posting_id"))
        if job_id is None:
            continue
        cols = [c for c in _IMPORT_COLS if c in row and row[c] is not None]
        cur = conn.execute(
            f"INSERT OR IGNORE INTO autopilot (source, job_id{''.join(',' + c for c in cols)})"
            f" VALUES (?,?{',?' * len(cols)})",
            (source, str(job_id), *(row[c] for c in cols)))
        n += cur.rowcount
    return n


def _waiting_retry(row: dict, now: datetime) -> bool:
    if not row.get("retry_at"):
        return False
    try:
        return datetime.fromisoformat(row["retry_at"]) > now
    except ValueError:
        return False


def _strip(text: str) -> str:
    for prefix in ("jobhub: ", "Jobarr: "):  # older rows hold the old text
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _minutes_left(retry_at: str, now: datetime) -> int:
    secs = (datetime.fromisoformat(retry_at) - now).total_seconds()
    return max(1, math.ceil(secs / 60))


def _state(cfg, conn, row: dict, stored, now: datetime) -> dict:
    """queue_state for one autopilot row and its stored job (or None)."""
    out = {"state": "", "label": "", "reason": None, "run_id": None, "fit": None,
           "retry_at": row.get("retry_at")}
    js = None
    if stored is not None:
        js = job_state(cfg, conn, (row["source"], stored["company"], row["job_id"]))
        out["run_id"] = js["run_id"]
        if js["run_id"] is not None:
            run = runs.get_run(conn, js["run_id"])
            out["fit"] = run["fit"] if run else None
    user = stored.get("user_status") if stored is not None else None
    if row["status"] == "applied" or user == "applied":
        return {**out, "state": "applied", "label": "Applied"}
    if user == "ignored":
        return {**out, "state": "ignored", "label": "Ignored"}
    if row["status"] == "held_up":
        reason = _strip(row.get("last_error") or "held up")
        return {**out, "state": "held_up", "label": f"Held up: {reason}", "reason": reason}
    if row["status"] in ("failed", "cancelled"):
        reason = _strip(row.get("last_error") or "cancelled")
        return {**out, "state": "stopped", "label": f"Stopped: {reason}", "reason": reason}
    st = js["state"] if js else "none"
    if st == "tailoring":
        return {**out, "state": "tailoring", "label": "Tailoring"}
    if st == "skipped":
        fit = out["fit"] if out["fit"] is not None else "?"
        return {**out, "state": "low_fit", "label": f"Skipped · low fit {fit}/10",
                "reason": "low fit"}
    if st == "failed":
        return {**out, "state": "tailor_failed", "label": "Tailoring failed",
                "reason": "tailoring failed"}
    if st == "ready":
        if js["open_questions"]:
            return {**out, "state": "needs_answers", "label": "Ready · needs answers"}
        if js["warnings"]:
            # decided here, like needs answers, so autopilot never starts the job
            return {**out, "state": "held_up", "label": f"Held up: {WARNINGS_REASON}",
                    "reason": WARNINGS_REASON}
        if _waiting_retry(row, now):
            n = _minutes_left(row["retry_at"], now)
            return {**out, "state": "retry_wait", "label": f"Ready · retry in {n} min",
                    "reason": _strip(row["last_error"]) if row.get("last_error") else None}
        return {**out, "state": "queued", "label": "Ready · queued"}
    return {**out, "state": "not_sent", "label": "Not tailored yet"}


def queue_state(cfg, conn: sqlite3.Connection, source: str, job_id: str, *,
                now=None) -> dict | None:
    """Why autopilot is (or isn't) applying one Sent job: {"state", "label", "reason",
    "run_id", "fit", "retry_at"}; None when the job was never Sent."""
    row = get_row(conn, source, job_id)
    if row is None:
        return None
    return _state(cfg, conn, row, _get_job(cfg, source, job_id), now or _now())


STOPPED_STATES = ("low_fit", "tailor_failed")


def _warnings_hold(row: dict, qs: dict) -> bool:
    """Held up only because the ready run's check found problems (Looks fine releases it)."""
    return row["status"] == "pending" and qs["state"] == "held_up"

# Ready jobs autopilot holds until the user answers, with the reason shown.
HELD_STATES = {"needs_answers": "answer questions"}


def _ids(source: str, job_id: str, stored, registry) -> dict:
    return {"source": source, "job_id": job_id, "posting_id": job_id,
            "company": stored["company"] if stored else "",
            "ref": _ref(registry, source, stored)}


def queue_view(cfg, conn: sqlite3.Connection, source: str, skip: frozenset = frozenset(),
               registry=None) -> dict:
    """{"next", "waiting", "needs_answers", "held_up", "stopped"} for one source, oldest
    request first. `next` is never a job in `skip` (ones the extension has blocked locally);
    `held_up` is jobs set aside until the user acts (held_up rows, and ready runs with check
    warnings); `stopped` is low-fit and failed-tailoring jobs, which autopilot won't apply
    until re-tailored."""
    ensure_table(conn)
    rows_ = [dict(r) for r in conn.execute(
        "SELECT * FROM autopilot WHERE source=? AND status IN ('pending','held_up')"
        " ORDER BY requested_at, job_id", (source,))]
    now = _now()
    nxt, waiting, needs, held, stopped = None, [], [], [], []
    for row in rows_:
        jid = row["job_id"]
        stored = _get_job(cfg, source, jid)
        # marked applied or ignored in jobhub: never auto-applied
        if stored is None or stored.get("user_status") in ("applied", "ignored"):
            continue
        qs = _state(cfg, conn, row, stored, now)
        ids = _ids(source, jid, stored, registry)
        item = {**ids, "title": stored["title"], "organization": stored["company_name"],
                "requested_at": row["requested_at"], "label": qs["label"]}
        if qs["state"] == "held_up":
            held.append({**item, "run_id": qs["run_id"], "reason": qs["reason"],
                         "step": row.get("held_step"), "warnings": _warnings_hold(row, qs)})
        elif row["status"] != "pending":
            continue
        elif qs["state"] == "tailoring":
            waiting.append(item)
        elif qs["state"] in HELD_STATES:
            needs.append({**item, "run_id": qs["run_id"], "reason": HELD_STATES[qs["state"]]})
        elif qs["state"] in STOPPED_STATES:
            stopped.append({**ids, "title": stored["title"],
                            "organization": stored["company_name"], "label": qs["label"],
                            "run_id": qs["run_id"]})
        elif qs["state"] == "queued" and nxt is None and jid not in skip:
            nxt = {**item, "attempts": row["attempts"]}
    if not plugins.enabled(cfg, source):
        nxt = None  # a plug-in that is off applies to nothing more; the other lists stay
    return {"next": nxt, "waiting": waiting, "needs_answers": needs, "held_up": held,
            "stopped": stopped}


def needs_answers(cfg, conn: sqlite3.Connection, limit: int = 50, registry=None) -> list[dict]:
    """Jobs autopilot is waiting on: Sent (pending), not marked applied or ignored, and
    their ready run has open questions (newest first), for the Runs page. Jobs whose run
    has unreviewed check warnings are held up instead (attention). Other jobs with open
    questions are the user's to apply to (Ready to apply)."""
    st = {k: r["status"] for k, r in rows(conn).items()}
    keys = conn.execute(
        "SELECT job_ats, job_company, job_id FROM runs"
        " WHERE job_ats IN (SELECT DISTINCT source FROM autopilot)"
        " GROUP BY job_ats, job_company, job_id ORDER BY MAX(id) DESC LIMIT ?",
        (limit,)).fetchall()
    out = []
    for k in keys:
        source, jid = k["job_ats"], k["job_id"]
        if st.get((source, jid)) != "pending":
            continue
        state = job_state(cfg, conn, (source, k["job_company"], jid))
        if state["state"] != "ready" or not state["open_questions"]:
            continue
        stored = _get_job(cfg, source, jid)
        if stored is not None and stored.get("user_status") in ("applied", "ignored"):
            continue
        out.append({
            **_ids(source, jid, stored, registry), "run_id": state["run_id"],
            "title": stored["title"] if stored else "",
            "organization": stored["company_name"] if stored else "",
            "autoapply": st.get((source, jid)),
            "reason": "answer questions",
        })
    return out


def attention(cfg, conn: sqlite3.Connection, limit: int = 50, registry=None) -> list[dict]:
    """Jobs autopilot stopped on, newest first: held up (including a ready run with check
    warnings), failed for good, or Sent but skipped for low fit / failed tailoring (pending,
    but never applied as they are)."""
    ensure_table(conn)
    now = _now()
    out = []
    for r in conn.execute(
            "SELECT * FROM autopilot WHERE status IN ('held_up','failed','pending')"
            " ORDER BY updated_at DESC"):
        if len(out) >= limit:
            break
        r = dict(r)
        stored = _get_job(cfg, r["source"], r["job_id"])
        # the user finished it some other way
        if stored is not None and stored.get("user_status") in ("applied", "ignored"):
            continue
        qs = _state(cfg, conn, r, stored, now)
        status, error = r["status"], r["last_error"]
        if status == "pending":
            if qs["state"] == "held_up":  # check warnings
                status, error = "held_up", qs["reason"]
            elif qs["state"] in STOPPED_STATES:
                status, error = qs["state"], qs["label"]
            else:
                continue
        out.append({
            **_ids(r["source"], r["job_id"], stored, registry),
            "status": status, "last_error": error,
            "attempts": r["attempts"], "run_id": qs["run_id"], "fit": qs["fit"],
            "label": qs["label"],
            "title": stored["title"] if stored else "",
            "organization": stored["company_name"] if stored else "",
            "warnings": _warnings_hold(r, qs), "step": r.get("held_step"),
        })
    return out


def applied(conn: sqlite3.Connection) -> list[dict]:
    """[{source, job_id, updated_at}] for every applied row, of every source (the tracker
    import's backfill)."""
    ensure_table(conn)
    return [dict(r) for r in conn.execute(
        "SELECT source, job_id, updated_at FROM autopilot WHERE status='applied'"
        " ORDER BY source, job_id")]
