"""`/api/profile`: the Profile (name, contact details, links) and the footer image."""

from __future__ import annotations

import os
import shutil

from flask import Blueprint, jsonify, request, send_file

from . import profile, runs, settings
from .config import Config

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_FOOTER = 1_000_000


def _err(message: str, code: int, **extra):
    return jsonify({"ok": False, "error": message, **extra}), code


def create_profile_api(cfg: Config) -> Blueprint:
    bp = Blueprint("profile_api", __name__, url_prefix="/api/profile")

    def view(conn, **extra) -> dict:
        p = profile.get(conn)
        return {"ok": True, "profile": p, "complete": profile.is_complete(p),
                "footer_image": profile.footer_path(cfg).is_file(), **extra}

    def mark_refresh(conn) -> None:
        settings.set_value(conn, profile.REFRESH_KEY, "1")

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
        conn = runs.connect(cfg.runs.runs_db)
        try:
            try:
                _, previous = profile.save(conn, data)
            except profile.ProfileError as e:
                return _err(str(e), 400, field=e.field)
            mark_refresh(conn)
            return jsonify(view(conn, previous=previous))
        finally:
            conn.close()

    @bp.get("/footer")
    def footer_get():
        path = profile.footer_path(cfg)
        if not path.is_file():
            return _err("No footer image.", 404)
        return send_file(path, mimetype="image/png", max_age=0)

    @bp.put("/footer")
    def footer_put():
        body = request.get_data(cache=False)
        if not body.startswith(PNG_SIGNATURE) or len(body) > MAX_FOOTER:
            return _err("Upload a PNG under 1 MB.", 400)
        path = profile.footer_path(cfg)
        path.parent.mkdir(parents=True, exist_ok=True)
        # footer.png is never missing: the old one is copied to footer.prev.png, and the new
        # one is written beside it and moved over the top in one step.
        new = path.with_name("footer.new.png")
        new.write_bytes(body)
        if path.exists():
            keep = path.with_name("footer.keep.png")
            shutil.copyfile(path, keep)
            os.replace(keep, path.with_name("footer.prev.png"))
        os.replace(new, path)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            mark_refresh(conn)
            return jsonify(view(conn))
        finally:
            conn.close()

    @bp.delete("/footer")
    def footer_delete():
        path = profile.footer_path(cfg)
        if path.exists():
            path.replace(path.with_name("footer.prev.png"))
        conn = runs.connect(cfg.runs.runs_db)
        try:
            mark_refresh(conn)
            return jsonify(view(conn))
        finally:
            conn.close()

    @bp.post("/footer/restore")
    def footer_restore():
        """Swap footer.png and footer.prev.png, so Undo works after a Remove or a Replace
        (and Undo of the Undo works too)."""
        path = profile.footer_path(cfg)
        prev = path.with_name("footer.prev.png")
        if not prev.is_file():
            return _err("Nothing to restore.", 404)
        if path.exists():
            tmp = path.with_name("footer.swap.png")
            path.replace(tmp)
            prev.replace(path)
            tmp.replace(prev)
        else:
            prev.replace(path)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            mark_refresh(conn)
            return jsonify(view(conn))
        finally:
            conn.close()

    return bp
