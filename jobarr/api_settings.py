"""`/api/settings`: the user's Jobarr settings (for now, Tailor at once)."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from . import db, runs, settings
from .config import Config


def _has_jobs(cfg: Config) -> bool:
    try:
        jc = db.read_conn(cfg.db_path)
        try:
            return jc.execute("SELECT 1 FROM jobs LIMIT 1").fetchone() is not None
        finally:
            jc.close()
    except Exception:  # noqa: BLE001 - no feed database yet
        return False


def feed_enabled(cfg: Config, conn) -> bool:
    """Whether the Jobs and Saved pages show: a saved value wins, else whether the feed has any jobs."""
    if settings.get_value(conn, settings.FEED_ENABLED) is not None:
        return settings.get_bool(conn, settings.FEED_ENABLED, False)
    return _has_jobs(cfg)


def create_settings_api(cfg: Config) -> Blueprint:
    bp = Blueprint("settings_api", __name__, url_prefix="/api/settings")

    def view(conn) -> dict:
        return {"ok": True,
                "tailor_at_once": settings.get_concurrency(conn, cfg.runs.concurrency),
                "footer_default": settings.get_bool(conn, settings.FOOTER_DEFAULT, False),
                "feed_enabled": feed_enabled(cfg, conn),
                "autopilot_submit_when_ready": settings.get_submit_mode(conn),
                "autopilot_daily_limit": settings.get_daily_limit(conn)}

    @bp.get("")
    def get():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return jsonify(view(conn))
        finally:
            conn.close()

    @bp.put("")
    def put():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        for key in (settings.FOOTER_DEFAULT, settings.FEED_ENABLED):
            if key in data and not isinstance(data[key], bool):
                return jsonify({"ok": False, "error": f"{key} must be true or false."}), 400
        # validate the autopilot values before saving anything
        try:
            if "autopilot_submit_when_ready" in data \
                    and data["autopilot_submit_when_ready"] not in settings.SUBMIT_MODES:
                raise ValueError("Submit when ready must be visible or hidden.")
            if "autopilot_daily_limit" in data:
                v = data["autopilot_daily_limit"]
                if isinstance(v, bool) or not isinstance(v, int) \
                        or not settings.MIN_DAILY_LIMIT <= v <= settings.MAX_DAILY_LIMIT:
                    raise ValueError(f"Daily limit must be a whole number from "
                                     f"{settings.MIN_DAILY_LIMIT} to {settings.MAX_DAILY_LIMIT}.")
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        others = (settings.FOOTER_DEFAULT, settings.FEED_ENABLED,
                  "autopilot_submit_when_ready", "autopilot_daily_limit")
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if "tailor_at_once" in data or not any(k in data for k in others):
                try:
                    settings.set_concurrency(conn, data.get("tailor_at_once"))
                except ValueError as e:
                    return jsonify({"ok": False, "error": str(e)}), 400
            for key in (settings.FOOTER_DEFAULT, settings.FEED_ENABLED):
                if key in data:
                    settings.set_bool(conn, key, data[key])
            if "autopilot_submit_when_ready" in data:
                settings.set_submit_mode(conn, data["autopilot_submit_when_ready"])
            if "autopilot_daily_limit" in data:
                settings.set_daily_limit(conn, data["autopilot_daily_limit"])
            return jsonify(view(conn))
        finally:
            conn.close()

    return bp
