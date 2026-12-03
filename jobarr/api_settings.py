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
                "feed_enabled": feed_enabled(cfg, conn)}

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
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if "tailor_at_once" in data or not any(
                    k in data for k in (settings.FOOTER_DEFAULT, settings.FEED_ENABLED)):
                try:
                    settings.set_concurrency(conn, data.get("tailor_at_once"))
                except ValueError as e:
                    return jsonify({"ok": False, "error": str(e)}), 400
            for key in (settings.FOOTER_DEFAULT, settings.FEED_ENABLED):
                if key in data:
                    settings.set_bool(conn, key, data[key])
            return jsonify(view(conn))
        finally:
            conn.close()

    return bp
