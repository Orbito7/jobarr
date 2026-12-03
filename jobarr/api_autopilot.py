"""`/api/autopilot/<source>/<job_id>/cancel` and `/requeue`: the web app's own autopilot
actions (the Runs page's Stop and Apply now). Behind the login, not the extension key.
Each request opens its own jobhub.db connection and closes it before returning."""

from __future__ import annotations

from flask import Blueprint, jsonify

from . import autopilot, runs
from .config import Config
from .logutil import log_action

NO_REQUEST = "Autopilot has no request for this job."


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


def create_autopilot_api(cfg: Config) -> Blueprint:
    bp = Blueprint("autopilot_api", __name__, url_prefix="/api")

    @bp.post("/autopilot/<source>/<job_id>/cancel")
    def cancel(source: str, job_id: str):
        return cancel_response(cfg, source, job_id)

    @bp.post("/autopilot/<source>/<job_id>/requeue")
    def requeue(source: str, job_id: str):
        return requeue_response(cfg, source, job_id, "autoapply_requeue")

    return bp
