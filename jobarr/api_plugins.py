"""`GET /api/plugins` (each plug-in with its setup issues), `/api/plugins/<key>` and `/api/plugins/<key>/remove`: the Settings page's plug-in switch and
Remove. Behind the login. The switch lives in the job store (the feed database), which the
web app, the worker and the poller all read. The app never deletes code: Remove turns an
add-on off and names its folder."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from . import autopilot, db, plugins, runs
from .config import Config
from .feed import db as feed_db
from .logutil import log_action


def _err(message: str, code: int):
    return jsonify({"ok": False, "error": message}), code


def _set(cfg: Config, key: str, enabled: bool) -> None:
    conn = db.write_conn(cfg.db_path)
    try:
        feed_db.set_plugin_enabled(conn, key, enabled)
    finally:
        conn.close()


def _busy(cfg: Config, key: str) -> tuple[int, int]:
    """(queued or running runs, autopilot jobs pending or held up) that the plug-in owns."""
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.ensure_table(conn)
        n_runs = conn.execute("SELECT COUNT(*) FROM runs WHERE job_ats=? AND status IN"
                              " ('queued','running')", (key,)).fetchone()[0]
        n_auto = conn.execute("SELECT COUNT(*) FROM autopilot WHERE source=? AND status IN"
                              " ('pending','held_up')", (key,)).fetchone()[0]
    finally:
        conn.close()
    return n_runs, n_auto


def create_plugins_api(cfg: Config) -> Blueprint:
    bp = Blueprint("plugins_api", __name__, url_prefix="/api/plugins")

    def _loaded(key: str):
        return current_app.config["ADAPTERS"].get(key)

    @bp.get("")
    def listing():
        from .api import plugin_entries  # lazy: api imports a lot
        return jsonify({"plugins": plugin_entries(cfg, current_app.config.get("ADAPTERS"))})

    @bp.post("/<key>")
    def switch(key: str):
        loaded = _loaded(key)
        if loaded is None:
            return _err("No plug-in with that key is loaded.", 404)
        body = request.get_json(silent=True)
        flag = body.get("enabled") if isinstance(body, dict) else None
        if not isinstance(flag, bool):
            return _err("Send {\"enabled\": true} or {\"enabled\": false}.", 400)
        _set(cfg, key, flag)
        log_action(cfg.log_path, "plugin_switch", f"{key} enabled={flag}")
        return jsonify({"ok": True, "enabled": flag})

    @bp.post("/<key>/remove")
    def remove(key: str):
        loaded = _loaded(key)
        if loaded is None:
            return _err("No plug-in with that key is loaded.", 404)
        if loaded.builtin:
            return _err("Built-in plug-ins can be turned off, not removed.", 400)
        n_runs, n_auto = _busy(cfg, key)
        if n_runs or n_auto:
            return _err(f"{loaded.label} still has {n_runs} queued runs and {n_auto} jobs "
                        "waiting for autopilot. Let them finish or cancel them first.", 409)
        _set(cfg, key, False)
        log_action(cfg.log_path, "plugin_remove", f"{key} folder={loaded.folder}")
        return jsonify({"ok": True, "folder": loaded.folder})

    return bp
