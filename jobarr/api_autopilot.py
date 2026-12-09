"""`/api/autopilot/<source>/<job_id>/request`, `/cancel` and `/requeue`: the web app's own autopilot
actions (the Runs page's Apply with autopilot, Stop and Apply now). Behind the login, not the extension key.
Each request opens its own jobhub.db connection and closes it before returning."""

from __future__ import annotations

from flask import Blueprint, jsonify

from . import answer_tasks, auth, autopilot, feedlink, plugin_api, plugins, runs
from .config import Config
from .logutil import log_action

NO_REQUEST = "Autopilot has no request for this job."
SUBMIT_CLAIMED = "Submit was already claimed for this job."


def _err(message: str, code: int):
    return jsonify({"ok": False, "error": message}), code


def requeue_response(cfg: Config, source: str, job_id: str, log_name: str):
    """Pending again with a fresh request: 404 with no row, 409 when applied (for good).
    Shared by the extension's and the web app's requeue routes."""
    conn = runs.connect(cfg.runs.runs_db)
    try:
        row = autopilot.get_row(conn, source, job_id)
        stamp = autopilot.requeue(conn, source, job_id) if row else None
    finally:
        conn.close()
    if row is None:
        return _err(NO_REQUEST, 404)
    if stamp is None:
        if row["held_step"] == autopilot.SUBMIT_LOCK_STEP and row["status"] != "applied":
            return _err(SUBMIT_CLAIMED, 409)
        return _err("Already applied.", 409)
    log_action(cfg.log_path, log_name, f"{source}/{job_id} requeued")
    return jsonify({"ok": True, "requested_at": stamp})


def cancel_response(cfg: Config, source: str, job_id: str):
    """Stops autopilot for one job (any status but applied); 404 with no row."""
    conn = runs.connect(cfg.runs.runs_db)
    try:
        changed = autopilot.set_cancelled(conn, source, job_id)
        row = autopilot.get_row(conn, source, job_id)
    finally:
        conn.close()
    if row is None:
        return _err(NO_REQUEST, 404)
    log_action(cfg.log_path, "autoapply_cancel", f"{source}/{job_id} changed={changed}")
    return jsonify({"ok": True, "source": source, "job_id": job_id, "posting_id": job_id,
                    "status": row["status"]})


def request_response(cfg: Config, source: str, job_id: str):
    """Asks autopilot to apply to a stored job (what the extension's Send does for a job it
    brings in): 404 for an unknown or non-apply source or job, 409 when the plug-in is off or
    the job is already applied (marked applied, or applied by autopilot)."""
    loaded = plugins.current().get(source)
    feed = None
    if loaded is not None and not plugins.is_apply(loaded):
        # a feed job (Simplify, ...) whose posting is on an apply board: it applies as that board's job
        feed = plugin_api.get_job(cfg, source, job_id)
        if feed is None:
            return _err("Job not found.", 404)
        target = feedlink.target_for(feed.get("url"))
        board = plugins.current().get(target["ats"]) if target else None
        if board is None or not plugins.is_apply(board):
            return _err("Autopilot isn't available for this job: its posting isn't on a job board "
                        "autopilot can apply on (Greenhouse, Lever or Ashby).", 404)
        if feed.get("user_status") in ("applied", "ignored"):
            return _err("Already applied." if feed["user_status"] == "applied"
                        else "This job is ignored.", 409)
        loaded = board
        existing = plugin_api.get_job(cfg, target["ats"], target["job_id"])
        if existing is not None and existing.get("user_status") == "applied":
            return _err("Already applied.", 409)
        if not plugins.enabled(cfg, target["ats"], loaded):
            return _err(f"{loaded.label} is turned off in Jobarr's Settings.", 409)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            feedlink.link(cfg, conn, feed, target)
        finally:
            conn.close()
        log_action(cfg.log_path, "feed_link",
                   f"{source}/{job_id} -> {target['ats']}/{target['company']}/{target['job_id']}")
        source, job_id = target["ats"], target["job_id"]
    if loaded is None or not plugins.is_apply(loaded):
        return _err("Autopilot isn't available for this source.", 404)
    if not plugins.enabled(cfg, source, loaded):
        return _err(f"{loaded.label} is turned off in Jobarr's Settings.", 409)
    stored = plugin_api.get_job(cfg, source, job_id)
    if stored is None:
        return _err("Job not found.", 404)
    if stored.get("user_status") == "applied":
        return _err("Already applied.", 409)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = autopilot.get_row(conn, source, job_id)
            if row is not None and row["status"] == "applied":
                conn.execute("ROLLBACK")
                return _err("Already applied.", 409)
            if row is not None and row["held_step"] == autopilot.SUBMIT_LOCK_STEP:
                conn.execute("ROLLBACK")
                return _err(SUBMIT_CLAIMED, 409)
            stamp = autopilot.request_apply(conn, source, job_id)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        # a ready job whose newest run has no application answers gets the answers-only step
        answer_tasks.ensure(cfg, conn, source, job_id, stored["company"])
    finally:
        conn.close()
    log_action(cfg.log_path, "autoapply_request", f"{source}/{job_id} requested")
    return jsonify({"ok": True, "source": source, "job_id": job_id, "posting_id": job_id,
                    "requested_at": stamp})


def create_autopilot_api(cfg: Config) -> Blueprint:
    bp = Blueprint("autopilot_api", __name__, url_prefix="/api")

    @bp.post("/autopilot/<source>/<job_id>/request")
    def request_apply(source: str, job_id: str):
        if not auth.runs_enabled():
            return _err("runs disabled: set JOBARR_PASSWORD", 503)
        return request_response(cfg, source, job_id)

    @bp.post("/autopilot/<source>/<job_id>/cancel")
    def cancel(source: str, job_id: str):
        return cancel_response(cfg, source, job_id)

    @bp.post("/autopilot/<source>/<job_id>/requeue")
    def requeue(source: str, job_id: str):
        return requeue_response(cfg, source, job_id, "autoapply_requeue")

    return bp
