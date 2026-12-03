"""`/api/applications*` and `/api/home`: the tracker (applications table) and the
Home page. Each request opens its own runs-DB connection. Nothing is hard-deleted.
"""

from __future__ import annotations

from datetime import date

from flask import Blueprint, Response, jsonify, request

from . import applications as apps
from . import posting_links
from . import home as home_mod
from . import runs
from .config import Config


def _err(message: str, code: int):
    return jsonify({"ok": False, "error": message}), code


def create_applications_api(cfg: Config) -> Blueprint:
    bp = Blueprint("applications_api", __name__, url_prefix="/api")

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    @bp.get("/applications")
    def list_():
        status = request.args.get("status")
        conn = runs.connect(cfg.runs.runs_db)
        try:
            rows = apps.list_apps(conn, status=status if status is not None else None)
            resolve = runs.application_resolver(conn)
            for r in rows:
                r["run_id"] = resolve(r)
            missing = [r["run_id"] for r in rows if not r.get("posting_url") and r.get("run_id")]
            found = []
            if missing:
                marks = ",".join("?" * len(missing))
                found = [dict(x) for x in conn.execute(
                    f"SELECT * FROM runs WHERE id IN ({marks})", missing)]
        finally:
            conn.close()
        urls = posting_links.run_urls(cfg, found)
        for r in rows:
            if not r.get("posting_url") and r.get("run_id"):
                r["posting_url"] = urls.get(r["run_id"])
        return jsonify({"ok": True, "applications": rows,
                        "status_values": list(cfg.tracker.status_values)})

    @bp.patch("/applications/<int:app_id>")
    def update(app_id: int):
        data = body()
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if apps.get(conn, app_id) is None:
                return _err("That application no longer exists.", 404)
            event_id = None
            if "notes" in data:
                if not isinstance(data["notes"], str):
                    return _err("Notes must be text.", 400)
                apps.set_notes(conn, app_id, data["notes"])
            if "status" in data:
                if not isinstance(data["status"], str):
                    return _err("Status must be text.", 400)
                via = "home" if data.get("via") == "home" else "tracker"
                event_id = apps.set_status(conn, app_id, data["status"], via) or None
            return jsonify({"ok": True, "application": apps.get(conn, app_id), "event_id": event_id})
        except apps.AppError as e:
            return _err(str(e), 400)
        finally:
            conn.close()

    @bp.delete("/applications/<int:app_id>")
    def remove(app_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            row = apps.get(conn, app_id)
            if row is None or row["archived"]:
                return _err("That application no longer exists.", 404)
            return jsonify({"ok": True, "event_id": apps.remove(conn, app_id, "tracker")})
        except apps.AppError as e:
            return _err(str(e), 404)
        finally:
            conn.close()

    @bp.post("/applications/events/<int:event_id>/undo")
    def undo(event_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return jsonify({"ok": True, "application": apps.undo(conn, event_id)})
        except apps.AppError as e:
            return _err(str(e), 409)
        finally:
            conn.close()

    @bp.get("/applications/search")
    def search():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return jsonify({"ok": True, "applications": apps.search(conn, request.args.get("q", ""))})
        finally:
            conn.close()

    @bp.get("/applications.csv")
    def export():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            text = apps.export_csv(conn)
        finally:
            conn.close()
        name = f"applications-{date.today().isoformat()}.csv"
        return Response(text, mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @bp.get("/home")
    def home():
        range_ = request.args.get("range", "all")
        if range_ not in home_mod.RANGES:
            return _err("Range must be week, month or all.", 400)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return jsonify({"ok": True, **home_mod.summary(cfg, conn, range_, date.today())})
        finally:
            conn.close()

    return bp
