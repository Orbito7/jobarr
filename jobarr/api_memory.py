"""`/api/memory*`: view and edit the facts every headless run reads.

DELETE archives (nothing is hard-deleted); restore undoes it. A text edit made here
archives the old wording and adds the new one with source `manual`. Each request opens its own runs-DB connection.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from . import memory, memory_tidy, runs
from .config import Config


def _err(message: str, code: int):
    return jsonify({"ok": False, "error": message}), code


def create_memory_api(cfg: Config) -> Blueprint:
    bp = Blueprint("memory_api", __name__, url_prefix="/api/memory")

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @bp.get("")
    def list_():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            facts = memory.list_facts(conn, include_archived=request.args.get("archived") == "1")
            return jsonify({"ok": True, "facts": facts, "topics": list(memory.TOPICS)})
        finally:
            conn.close()

    @bp.get("/tidy")
    def tidy_status():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return jsonify({"ok": True, **memory_tidy.status(conn)})
        finally:
            conn.close()

    @bp.post("/tidy")
    def tidy_now():
        """Ask the worker to tidy; it does so the next time it is idle."""
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if len(memory.list_facts(conn)) < 2:
                return _err("Not enough facts to tidy.", 400)
            memory_tidy.request(conn)
            return jsonify({"ok": True, **memory_tidy.status(conn)}), 202
        finally:
            conn.close()

    @bp.post("/tidy/<int:tidy_id>/undo")
    def tidy_undo(tidy_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            res = memory_tidy.undo(conn, tidy_id)
            if res is None:
                return _err("Nothing to undo.", 404)
            return jsonify({"ok": True, **res, **memory_tidy.status(conn)})
        finally:
            conn.close()

    @bp.post("")
    def create():
        data = body()
        conn = runs.connect(cfg.runs.runs_db)
        try:
            fid = memory.add_fact(conn, data.get("topic"), data.get("fact"), "manual")
            return jsonify({"ok": True, "fact": memory.get_fact(conn, fid)}), 201
        except memory.MemoryError as e:
            return _err(str(e), 400)
        finally:
            conn.close()

    @bp.patch("/<int:fact_id>")
    def update(fact_id: int):
        data = body()
        conn = runs.connect(cfg.runs.runs_db)
        try:
            new_id = memory.update_fact(conn, fact_id, topic=data.get("topic"),
                                        fact=data.get("fact"), source="manual")
            if new_id is None:
                return _err("Fact not found.", 404)
            # a changed text is a new fact; the old wording stays as archived fact `replaced_id`
            return jsonify({"ok": True, "fact": memory.get_fact(conn, new_id),
                            "replaced_id": fact_id if new_id != fact_id else None})
        except memory.MemoryError as e:
            return _err(str(e), 400)
        finally:
            conn.close()

    @bp.delete("/<int:fact_id>")
    def archive(fact_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if not memory.archive_fact(conn, fact_id):
                return _err("Fact not found.", 404)
            return jsonify({"ok": True})
        finally:
            conn.close()

    @bp.post("/<int:fact_id>/restore")
    def restore(fact_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if not memory.restore_fact(conn, fact_id):
                return _err("Fact not found.", 404)
            return jsonify({"ok": True, "fact": memory.get_fact(conn, fact_id)})
        finally:
            conn.close()

    return bp
