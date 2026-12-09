"""Writing a job's user_status, and what follows from it. Flask-free; db (jobwatch) is
imported inside the function because the worker image has no jobwatch."""

from __future__ import annotations

from typing import Any

from . import applications as apps_mod, runs as runs_mod
from .config import Config
from .logutil import log_action
from . import autopilot, feedlink


def set_job_status(cfg: Config, ats: str, company: str, job_id: str, value: str,
                   via: str = "mark_applied") -> str:
    """The one write path for a job's user_status (POST /api/jobs/status, and the
    extension's autopilot marking a job applied). Raises ValueError on a bad value.
    Returns the status the job had before ("" when it had none or the job is unknown)."""
    from . import db  # lazy: the worker image has no jobwatch

    twins = _twins(cfg, (ats, company, job_id))
    main = twins[-1]  # the board job when linked: the tracker and autopilot know the job by it
    conn = db.read_conn(cfg.db_path)
    try:
        asked = db.get_job(conn, ats, company, job_id)
        before = db.get_job(conn, *main)
    finally:
        conn.close()
    for key in dict.fromkeys([(ats, company, job_id), *twins]):  # a feed job and its board twin match
        db.update_user_status(cfg.db_path, *key, value)
        log_action(cfg.log_path, "user_status", f"{key[0]}/{key[1]}/{key[2]} -> {value!r}")
    if value == "applied":
        _tracker_applied(cfg, before, via)
    elif before is not None and before["user_status"] == "applied":
        _tracker_unapplied(cfg, *main)
        _autopilot_unapplied(cfg, main[0], main[2])
    return (asked["user_status"] or "") if asked is not None else ""


def _twins(cfg: Config, key: tuple) -> list[tuple]:
    """[feed key, board key] when `key` is either side of a feed link, else [key]."""
    try:
        conn = runs_mod.connect(cfg.runs.runs_db)
        try:
            row = feedlink.link_for(conn, *key)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - the mark itself must not depend on the link
        row = None
    return list(feedlink.keys_of(row)) if row else [key]


def _tracker_applied(cfg: Config, row: Any, via: str) -> None:
    """Records the job as applied in the applications table. Best-effort: the job is
    already marked applied, so a tracker problem is logged, never raised."""
    if row is None:
        return
    key = apps_mod.job_key(row["ats"], row["company"], row["job_id"])
    try:
        conn = runs_mod.connect(cfg.runs.runs_db)
        try:
            app_id = apps_mod.record_applied(
                conn, posting_key=key, company=row["company_name"] or "", role=row["title"] or "",
                source=row["ats"], posting_url=row["url"], via=via)
        finally:
            conn.close()
        log_action(cfg.log_path, "tracker_applied", f"{key} row={app_id}")
    except Exception as e:  # noqa: BLE001 - see docstring
        log_action(cfg.log_path, "tracker_applied_error", f"{key} {e}")


def _tracker_unapplied(cfg: Config, ats: str, company: str, job_id: str) -> None:
    """Mark applied was taken back: revert the mark if nothing happened since."""
    key = apps_mod.job_key(ats, company, job_id)
    try:
        conn = runs_mod.connect(cfg.runs.runs_db)
        try:
            reverted = apps_mod.unmark_applied(conn, key)
        finally:
            conn.close()
        log_action(cfg.log_path, "tracker_unapplied", f"{key} reverted={reverted}")
    except Exception as e:  # noqa: BLE001 - best-effort, like _tracker_applied
        log_action(cfg.log_path, "tracker_unapplied_error", f"{key} {e}")


def _autopilot_unapplied(cfg: Config, source: str, job_id: str) -> None:
    """Mark applied was taken back: autopilot's row for the job (if any) leaves `applied` too,
    or the job would sit in neither the queue nor Ready to apply. Marking it applied
    again shows Applied everywhere (user_status wins), so this is reversible."""
    try:
        conn = runs_mod.connect(cfg.runs.runs_db)
        try:
            released = autopilot.release_applied(conn, source, job_id)
        finally:
            conn.close()
        log_action(cfg.log_path, "autoapply_unapplied", f"{source}/{job_id} released={released}")
    except Exception as e:  # noqa: BLE001 - best-effort, like _tracker_unapplied
        log_action(cfg.log_path, "autoapply_unapplied_error", f"{source}/{job_id} {e}")
