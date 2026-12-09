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
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from . import answer_tasks, feedlink, plugins, runs, settings
from .jobstate import job_state

RETRY_AFTER = timedelta(minutes=30)
MAX_ATTEMPTS = 2
STATUSES = ("pending", "applied", "cancelled", "held_up", "failed")
WARNINGS_REASON = "Check found problems"
UNMARKED_REASON = "Un-marked applied in Jobarr"
SUBMIT_LOCK_STEP = "submit-unconfirmed"
SUBMIT_CLAIMED_REASON = "Submit claimed — waiting for confirmation"
_LOCKED = f"(status='applied' OR held_step='{SUBMIT_LOCK_STEP}')"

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
    held_questions TEXT,
    progress_step TEXT,
    progress_detail TEXT,
    progress_at TEXT,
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


_stamp_lock = threading.Lock()
_last_stamp: Optional[datetime] = None


def _parse_stamp(text) -> Optional[datetime]:
    if not isinstance(text, str) or not text:
        return None
    try:
        t = datetime.fromisoformat(text)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _stamp(after: Optional[str] = None) -> str:
    """A request stamp, strictly greater than every earlier one from this process (bumped by a
    microsecond on a tie) and than `after` (a stored stamp, e.g. one another process wrote), so
    a newer request always compares newer in `stale` and `claim`."""
    global _last_stamp
    with _stamp_lock:
        t = _now()
        if _last_stamp is not None and t <= _last_stamp:
            t = _last_stamp + timedelta(microseconds=1)
        prev = _parse_stamp(after)
        if prev is not None and t <= prev:
            t = prev + timedelta(microseconds=1)
        _last_stamp = t
        return t.isoformat(timespec="microseconds")


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(autopilot)")}
    for col in ("held_questions", "progress_step", "progress_detail", "progress_at"):
        if col not in have:
            try:
                conn.execute(f"ALTER TABLE autopilot ADD COLUMN {col} TEXT")
            except sqlite3.OperationalError:  # another connection added it first
                pass


QUESTION_TYPES = ("text", "textarea", "select", "radio", "checkbox", "file", "other")
MAX_QUESTIONS = 30
MAX_QUESTION_LEN = 500
MAX_OPTIONS = 50
MAX_OPTION_LEN = 200


def clean_questions(value) -> Optional[list]:
    """The form questions an extension report lists: [{question, type, options?}]. None when
    the value is malformed (not a list, too long, a bad item); None input means "none"."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_QUESTIONS:
        return None
    out = []
    for q in value:
        if not isinstance(q, dict):
            return None
        text, kind, opts = q.get("question"), q.get("type"), q.get("options")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_QUESTION_LEN \
                or kind not in QUESTION_TYPES:
            return None
        item = {"question": text.strip(), "type": kind}
        if opts is not None:
            if not isinstance(opts, list) or len(opts) > MAX_OPTIONS \
                    or any(not isinstance(o, str) or len(o) > MAX_OPTION_LEN for o in opts):
                return None
            if opts:
                item["options"] = opts
        out.append(item)
    return out


def held_questions(row: Optional[dict]) -> list:
    """The questions stored on an autopilot row (as get_row returns it) while it is held up."""
    if not row or row.get("status") != "held_up" or not row.get("held_questions"):
        return []
    try:
        data = json.loads(row["held_questions"])
    except ValueError:
        return []
    return data if isinstance(data, list) else []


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


def _apply_url(registry, source: str, stored) -> str:
    """The URL autopilot opens: the adapter's `apply_url(job)`, else the stored job's url."""
    loaded = registry.get(source) if registry is not None else None
    url = None
    if loaded is not None:
        try:
            url = plugins.call(loaded, "apply_url", stored, default=None)
        except Exception:  # noqa: BLE001 - a bad apply_url must not stop the queue
            url = None
    return (url if isinstance(url, str) and url else None) or stored.get("url") or ""


def request_apply(conn: sqlite3.Connection, source: str, job_id: str) -> str:
    """A Send: pending again with a fresh attempt count; an applied row, or one whose submit was
    claimed (held_step "submit-unconfirmed"), is left exactly as it is."""
    ensure_table(conn)
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        now = _iso(_now())
        prev = conn.execute("SELECT requested_at FROM autopilot WHERE source=? AND job_id=?",
                            (source, job_id)).fetchone()
        stamp = _stamp(prev[0] if prev else None)
        keep = _LOCKED
        conn.execute(
            "INSERT INTO autopilot (source, job_id, requested_at, status, updated_at)"
            " VALUES (?,?,?,'pending',?)"
            " ON CONFLICT(source, job_id) DO UPDATE SET"
            f"  status = CASE WHEN {keep} THEN status ELSE 'pending' END,"
            f"  requested_at = CASE WHEN {keep} THEN requested_at ELSE excluded.requested_at END,"
            f"  last_error = CASE WHEN {keep} THEN last_error ELSE NULL END,"
            f"  retry_at = CASE WHEN {keep} THEN retry_at ELSE NULL END,"
            f"  attempts = CASE WHEN {keep} THEN attempts ELSE 0 END,"
            f"  held_step = CASE WHEN {keep} THEN held_step ELSE NULL END,"
            f"  progress_step = CASE WHEN {keep} THEN progress_step ELSE NULL END,"
            f"  progress_detail = CASE WHEN {keep} THEN progress_detail ELSE NULL END,"
            f"  progress_at = CASE WHEN {keep} THEN progress_at ELSE NULL END,"
            "  updated_at = excluded.updated_at",
            (source, job_id, stamp, now),
        )
        r = conn.execute("SELECT requested_at FROM autopilot WHERE source=? AND job_id=?",
                         (source, job_id)).fetchone()
        if own:
            conn.execute("COMMIT")
        return r[0] if r else stamp
    except BaseException:
        if own and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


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


def rows_for(conn: sqlite3.Connection, source: str) -> dict:
    """{job_id: full row} for one source."""
    ensure_table(conn)
    return {r["job_id"]: dict(r) for r in conn.execute(
        "SELECT * FROM autopilot WHERE source=?", (source,))}


def rows(conn: sqlite3.Connection) -> dict:
    """{(source, job_id): full row} for every job autopilot has been asked about."""
    ensure_table(conn)
    return {(r["source"], r["job_id"]): dict(r) for r in conn.execute("SELECT * FROM autopilot")}


_CLEAR_PROGRESS = "progress_step=NULL, progress_detail=NULL, progress_at=NULL"
MAX_PROGRESS_STEP = 40
MAX_PROGRESS_DETAIL = 200


def set_progress(conn: sqlite3.Connection, source: str, job_id: str, step: str,
                 detail: str) -> bool:
    """The extension's live progress while it applies: the row must be pending or claimed
    (held up on its submit lock). Replaces the last report; no event row. False otherwise."""
    ensure_table(conn)
    now = _iso(_now())
    # a late report must not revive progress after a hold or while a retry delay is running;
    # a claimed submit takes reports only in its just-claimed state
    cur = conn.execute(
        "UPDATE autopilot SET progress_step=?, progress_detail=?, progress_at=?"
        " WHERE source=? AND job_id=? AND ("
        "  (status='pending' AND (retry_at IS NULL OR retry_at <= ?))"
        f" OR (status='held_up' AND held_step='{SUBMIT_LOCK_STEP}' AND last_error=?))",
        (step, detail, now, source, job_id, now, SUBMIT_CLAIMED_REASON),
    )
    return cur.rowcount > 0


def is_claimed(row: Optional[dict]) -> bool:
    """The extension claimed the submit and waits for the confirmation: held on its lock, but
    in flight, not something the user has to act on."""
    return bool(row) and row.get("status") == "held_up" \
        and row.get("held_step") == SUBMIT_LOCK_STEP \
        and row.get("last_error") == SUBMIT_CLAIMED_REASON


def progress_of(row: Optional[dict]) -> Optional[dict]:
    """{step, detail, at} from a row, or None when nothing has been reported."""
    if not row or not row.get("progress_step") or row.get("status") not in ("pending", "held_up"):
        return None
    if row["status"] == "held_up" and row.get("held_step") != SUBMIT_LOCK_STEP:
        return None
    return {"step": row["progress_step"], "detail": row.get("progress_detail") or "",
            "at": row.get("progress_at")}


def set_applied(conn: sqlite3.Connection, source: str, job_id: str) -> None:
    ensure_table(conn)
    now = _iso(_now())
    conn.execute(
        "INSERT INTO autopilot (source, job_id, requested_at, status, updated_at)"
        " VALUES (?,?,?,'applied',?)"
        " ON CONFLICT(source, job_id) DO UPDATE SET status='applied', last_error=NULL,"
        "  retry_at=NULL, held_questions=NULL, "
        f" {_CLEAR_PROGRESS}, updated_at=excluded.updated_at",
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
        f"UPDATE autopilot SET last_error=?, retry_at=?, updated_at=?, attempts=attempts+1, {_CLEAR_PROGRESS},"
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
                step: Optional[str], questions: Optional[list] = None) -> bool:
    """A problem specific to this job that won't fix itself: set aside until the user acts.
    `questions` (already cleaned) are what the live form still needs; each report replaces them."""
    ensure_table(conn)
    stored = json.dumps(questions, ensure_ascii=False) if questions else None
    cur = conn.execute(
        f"UPDATE autopilot SET status='held_up', last_error=?, held_step=?, updated_at=?, {_CLEAR_PROGRESS},"
        " held_questions=? WHERE source=? AND job_id=? AND status IN ('pending','failed')",
        (error[:500], step, _iso(_now()), stored, source, job_id),
    )
    if cur.rowcount == 0 and step == SUBMIT_LOCK_STEP:
        # the extension's own timeout report: refine the reason, keep the claim lock as is
        cur = conn.execute(
            f"UPDATE autopilot SET last_error=?, updated_at=?, held_questions=?, {_CLEAR_PROGRESS}"
            " WHERE source=? AND job_id=? AND status='held_up' AND held_step=?",
            (error[:500], _iso(_now()), stored, source, job_id, SUBMIT_LOCK_STEP),
        )
    if cur.rowcount == 0:
        # a claimed submit stays claimed (step and lock untouched), but the report means the
        # tab is done with it: its stale progress must not linger as "Looks stuck"
        conn.execute(
            f"UPDATE autopilot SET {_CLEAR_PROGRESS}"
            " WHERE source=? AND job_id=? AND status='held_up' AND held_step=?",
            (source, job_id, SUBMIT_LOCK_STEP),
        )
    return cur.rowcount > 0


def set_cancelled(conn: sqlite3.Connection, source: str, job_id: str) -> bool:
    """Withdraws the request (any status but applied; a claimed submit stays claimed).
    False if there's no such row."""
    ensure_table(conn)
    cur = conn.execute(
        f"UPDATE autopilot SET status='cancelled', updated_at=?, {_CLEAR_PROGRESS}"
        " WHERE source=? AND job_id=? AND status!='applied'"
        f" AND COALESCE(held_step, '') != '{SUBMIT_LOCK_STEP}'",
        (_iso(_now()), source, job_id),
    )
    return cur.rowcount > 0


def release_applied(conn: sqlite3.Connection, source: str, job_id: str) -> bool:
    """The user took "applied" back in jobhub: the applied row becomes cancelled, so the
    job is theirs to apply to (Ready to apply) and a new Send or Apply now can queue it.
    Never queues it by itself. The only writer that moves a row out of `applied`.
    False if there's no applied row."""
    ensure_table(conn)
    now = _iso(_now())
    # A row autopilot claimed keeps its submit lock (the extension may have pressed Submit): it
    # is held up, not cancelled, so no Send, Apply now or claim can submit it a second time.
    # Done in one conditional UPDATE so an interleaved confirmation cannot clear the lock.
    cur = conn.execute(
        "UPDATE autopilot SET"
        f" status = CASE WHEN held_step='{SUBMIT_LOCK_STEP}' THEN 'held_up' ELSE 'cancelled' END,"
        f" last_error=?, retry_at=NULL, {_CLEAR_PROGRESS},"
        f" held_step = CASE WHEN held_step='{SUBMIT_LOCK_STEP}' THEN held_step ELSE NULL END,"
        " updated_at=? WHERE source=? AND job_id=? AND status='applied'",
        (UNMARKED_REASON, now, source, job_id),
    )
    return cur.rowcount > 0


def applied_since(conn: sqlite3.Connection, hours: int = 24) -> int:
    """How many autopilot jobs (all sources) reached "applied" in the last `hours`."""
    ensure_table(conn)
    cut = _iso(_now() - timedelta(hours=hours))
    return conn.execute("SELECT COUNT(*) FROM autopilot WHERE status='applied' AND updated_at>=?",
                        (cut,)).fetchone()[0]


def limit_state(conn: sqlite3.Connection) -> dict:
    """{applied_24h, max, reached}: the daily limit against the last 24 hours."""
    n, cap = applied_since(conn), settings.get_daily_limit(conn)
    return {"applied_24h": n, "max": cap, "reached": n >= cap}


def claim(conn: sqlite3.Connection, cfg, source: str, job_id: str, run_id: int,
          requested_at: str | None = None, registry=None) -> tuple[bool, str]:
    """The extension's claim, just before it presses Submit: atomically moves a pending row to
    held_up (step "submit-unconfirmed"), so no second client or profile can claim it and an
    unconfirmed submit is never retried. `set_applied` still ends it when confirmation comes.
    Refused unless the plug-in is on, the request is current, the job is open and its ready
    run `run_id` has no open questions or warnings. Returns (claimed, reason)."""
    ensure_table(conn)
    if limit_state(conn)["reached"]:
        return False, "Daily limit reached."
    if not isinstance(requested_at, str) or not requested_at:
        return False, "Missing request stamp."
    reg = registry if registry is not None else plugins.current()
    if not plugins.enabled(cfg, source, reg.get(source)):
        return False, "Plug-in is turned off."
    feedlink.sync_runs(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = get_row(conn, source, job_id)
        if row is None or row["status"] != "pending":
            conn.execute("ROLLBACK")
            return False, "Autopilot has no pending request for this job."
        if row["requested_at"] != requested_at:
            conn.execute("ROLLBACK")
            return False, "Request is stale."
        stored = _get_job(cfg, source, job_id)
        if stored is None or stored.get("user_status") in ("applied", "ignored"):
            conn.execute("ROLLBACK")
            return False, "Job is applied, ignored or missing."
        js = job_state(cfg, conn, (source, stored["company"], job_id))
        if js["state"] != "ready" or js["run_id"] != run_id:
            conn.execute("ROLLBACK")
            return False, "The ready run changed."
        if js["open_questions"] or js["warnings"]:
            conn.execute("ROLLBACK")
            return False, "The run has open questions or check warnings."
        cur = conn.execute(
            "UPDATE autopilot SET status='held_up', held_step=?,"
            " last_error=?, updated_at=? WHERE source=? AND job_id=? AND status='pending'",
            (SUBMIT_LOCK_STEP, SUBMIT_CLAIMED_REASON, _iso(_now()),
             source, job_id))
        conn.execute("COMMIT")
        if cur.rowcount == 0:
            return False, "Autopilot has no pending request for this job."
        return True, "claimed"
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def requeue(conn: sqlite3.Connection, source: str, job_id: str) -> str | None:
    """The user's "Apply now" / "Re-queue": pending again with a fresh request and attempt
    count. None when there's no row, it's applied (applied is for good) or its submit was
    claimed (the extension may have pressed Submit)."""
    ensure_table(conn)
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        now = _iso(_now())
        prev = conn.execute("SELECT requested_at FROM autopilot WHERE source=? AND job_id=?",
                            (source, job_id)).fetchone()
        stamp = _stamp(prev[0] if prev else None)
        cur = conn.execute(
            "UPDATE autopilot SET status='pending', attempts=0, retry_at=NULL, last_error=NULL,"
            f" held_step=NULL, {_CLEAR_PROGRESS},"
            " requested_at=?, updated_at=? WHERE source=? AND job_id=? AND status!='applied'"
            f" AND COALESCE(held_step, '') != '{SUBMIT_LOCK_STEP}'",
            (stamp, now, source, job_id))
        if own:
            conn.execute("COMMIT")
        return stamp if cur.rowcount > 0 else None
    except BaseException:
        if own and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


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
        newest = runs.get_run(conn, js["run_id"]) if js["run_id"] is not None else None
        if newest is not None and newest["status"] == "canceled":
            return {**out, "state": "tailor_canceled", "label": "Tailoring canceled",
                    "reason": "tailoring canceled"}
        return {**out, "state": "tailor_failed", "label": "Tailoring failed",
                "reason": "tailoring failed"}
    if st == "ready":
        if answer_tasks.active(conn, row["source"], row["job_id"], now):
            # Claude is writing the job's application answers: not the extension's yet
            return {**out, "state": "answering", "label": answer_tasks.LABEL}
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


WAITING_STATES = ("tailoring", "answering", "retry_wait")
STOPPED_STATES = ("low_fit", "tailor_failed", "tailor_canceled")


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
    feedlink.sync_runs(conn)  # runs made on a linked feed job join its board job
    rows_ = [dict(r) for r in conn.execute(
        "SELECT * FROM autopilot WHERE source=? AND status IN ('pending','held_up')"
        " ORDER BY requested_at, job_id", (source,))]
    now = _now()
    reg = registry if registry is not None else plugins.current()
    nxt, waiting, needs, held, stopped = None, [], [], [], []
    for row in rows_:
        jid = row["job_id"]
        stored = _get_job(cfg, source, jid)
        # marked applied or ignored in jobhub: never auto-applied
        if stored is None or stored.get("user_status") in ("applied", "ignored"):
            continue
        if row["status"] == "pending":
            answer_tasks.ensure(cfg, conn, source, jid, stored["company"])
        qs = _state(cfg, conn, row, stored, now)
        ids = _ids(source, jid, stored, reg)
        item = {**ids, "title": stored["title"], "organization": stored["company_name"],
                "requested_at": row["requested_at"], "label": qs["label"]}
        if qs["state"] == "held_up":
            held.append({**item, "run_id": qs["run_id"], "reason": qs["reason"],
                         "step": row.get("held_step"), "warnings": _warnings_hold(row, qs)})
        elif row["status"] != "pending":
            continue
        elif qs["state"] in WAITING_STATES:
            waiting.append({**item, "state": qs["state"]})
        elif qs["state"] in HELD_STATES:
            needs.append({**item, "run_id": qs["run_id"], "reason": HELD_STATES[qs["state"]]})
        elif qs["state"] in STOPPED_STATES:
            stopped.append({**ids, "title": stored["title"],
                            "organization": stored["company_name"], "label": qs["label"],
                            "run_id": qs["run_id"]})
        elif qs["state"] == "queued" and nxt is None and jid not in skip:
            nxt = {**item, "url": _apply_url(reg, source, stored), "attempts": row["attempts"],
                   "run_id": qs["run_id"]}  # the ready run the claim names
    if not plugins.enabled(cfg, source, reg.get(source)):
        nxt = None  # a plug-in that is off applies to nothing more; the other lists stay
    limit = limit_state(conn)
    if limit["reached"]:
        nxt = None  # the daily limit is spent; the other lists stay
    return {"next": nxt, "waiting": waiting, "needs_answers": needs, "held_up": held,
            "stopped": stopped, "limit": limit}


def needs_answers(cfg, conn: sqlite3.Connection, limit: int = 50, registry=None) -> list[dict]:
    """Jobs autopilot is waiting on: Sent (pending), not marked applied or ignored, and
    their ready run has open questions (newest first), for the Runs page. Jobs whose run
    has unreviewed check warnings are held up instead (attention). Other jobs with open
    questions are the user's to apply to (Ready to apply)."""
    st = {k: r["status"] for k, r in rows(conn).items()}
    keys = conn.execute(
        "SELECT job_ats, job_company, job_id FROM runs"
        " WHERE job_ats IN (SELECT DISTINCT source FROM autopilot) AND archived_at IS NULL"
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


QUEUED_STATES = ("queued", "tailoring", "answering", "retry_wait", "applying")


def queued(cfg, conn: sqlite3.Connection, limit: int = 50, registry=None) -> list[dict]:
    """Jobs autopilot has in hand and will apply to without the user: Sent (pending), not
    marked applied or ignored, and queued, still tailoring or waiting out a retry delay
    (oldest request first), for the Runs page."""
    ensure_table(conn)
    now = _now()
    reg = registry if registry is not None else plugins.current()
    out = []
    for r in conn.execute(
            "SELECT * FROM autopilot WHERE status='pending'"
            " OR (status='held_up' AND held_step=? AND last_error=?)"
            " ORDER BY requested_at ASC, job_id ASC", (SUBMIT_LOCK_STEP, SUBMIT_CLAIMED_REASON)):
        if len(out) >= limit:
            break
        r = dict(r)
        stored = _get_job(cfg, r["source"], r["job_id"])
        if stored is None or stored.get("user_status") in ("applied", "ignored"):
            continue
        qs = _state(cfg, conn, r, stored, now)
        claimed = is_claimed(r)
        state = "applying" if claimed else qs["state"]
        if state not in QUEUED_STATES:
            continue
        out.append({
            **_ids(r["source"], r["job_id"], stored, reg),
            "run_id": qs["run_id"], "title": stored["title"],
            "organization": stored["company_name"], "state": state,
            "label": qs["label"], "retry_at": qs["retry_at"],
            "url": _apply_url(reg, r["source"], stored),
            "progress": progress_of(r) if state in ("queued", "applying") else None,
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
        if is_claimed(r):  # the extension is submitting it: in flight, listed under applying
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
            "held_questions": held_questions(r),
        })
    return out


def applied(conn: sqlite3.Connection) -> list[dict]:
    """[{source, job_id, updated_at}] for every applied row, of every source (the tracker
    import's backfill)."""
    ensure_table(conn)
    return [dict(r) for r in conn.execute(
        "SELECT source, job_id, updated_at FROM autopilot WHERE status='applied'"
        " ORDER BY source, job_id")]
