"""`/api/setup`: the first-run steps."""

from __future__ import annotations

from flask import Blueprint, jsonify

from . import runs, setup_state
from .config import Config


def create_setup_api(cfg: Config) -> Blueprint:
    bp = Blueprint("setup_api", __name__, url_prefix="/api/setup")

    @bp.get("")
    def get():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            steps = setup_state.steps(cfg, conn)
            blocking = setup_state.blocking(cfg, conn)
        finally:
            conn.close()
        return jsonify({"ok": True, "steps": steps, "complete": all(s["done"] for s in steps),
                        "blocking": blocking})

    return bp
