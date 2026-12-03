"""Writing a job's user_status, and what follows from it. Flask-free; db (jobwatch) is
imported inside the function because the worker image has no jobwatch."""

from __future__ import annotations

from typing import Any

from . import applications as apps_mod, runs as runs_mod
from .config import Config
from .logutil import log_action
from . import autopilot


def set_job_status(cfg: Config, ats: str, company: str, job_id: str, value: str,
                   via: str = "mark_applied") -> str:
    """The one write path for a job's user_status (POST /api/jobs/status, and the
    extension's autopilot marking a job applied). Raises ValueError on a bad value.
    Returns the status the job had before ("" when it had none or the job is unknown)."""
    from . import db  # lazy: the worker image has no jobwatch

    conn = db.read_conn(cfg.db_path)
    try:
        before = db.get_job(conn, ats, company, job_id)
    finally:
        conn.close()
    db.update_user_status(cfg.db_path, ats, company, job_id, value)
    log_action(cfg.log_path, "user_status", f"{ats}/{company}/{job_id} -> {value!r}")
    if value == "applied":
        _tracker_applied(cfg, before, via)
    elif before is not None and before["user_status"] == "applied":
        _tracker_unapplied(cfg, ats, company, job_id)
        _autopilot_unapplied(cfg, ats, job_id)
    return (before["user_status"] or "") if before is not None else ""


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
