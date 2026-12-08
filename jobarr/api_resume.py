"""`/api/resume*`: the master resume page. The web app only writes rows (drafts) and does the
Approve / Undo compare-and-swaps; the worker does the Claude edit, the check gate and the
backup. Each request opens its own runs-DB connection."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional

from flask import Blueprint, jsonify, request, send_file

from . import auth, memory, profile, resume_backup, resume_import as ri, resume_store as rs, runs, settings
from .config import Config
from .resume_diff import changes, latex_diff
from .resume_tex import TexError, has_blocks, normalize, size_problem, splice, split

MAX_REQUEST = 20_000
NO_LIVE = "No master resume yet. Load one on the server first."
CHANGED = ("The resume changed since you opened it. Your text is kept; copy it, then reload to "
           "start from the new version.")
BAD_DETAILS = "Check your details above the resume."
UNLOCK_EXPIRED = "Unlock layout expired. Unlock again; your text is kept."
_FILE_NAME = re.compile(r"^(resume\.pdf|page-\d{1,3}\.png)$")
_PAGE = re.compile(r"^page-(\d+)\.png$")


def _err(message: str, code: int, **extra):
    return jsonify({"ok": False, "error": message, **extra}), code


def _body_of(full: str) -> str:
    try:
        return split(full)[1]
    except TexError:
        return full


def create_resume_api(cfg: Config) -> Blueprint:
    bp = Blueprint("resume_api", __name__, url_prefix="/api/resume")
    root = rs.resume_dir(cfg)

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def files(kind: str, ident: int) -> tuple[Optional[str], list[str]]:
        d = rs.artifact_dir(root, kind, ident)
        base = f"/api/resume/files/{kind}/{ident}/"
        pages = []
        if d.is_dir():
            for p in d.iterdir():
                m = _PAGE.match(p.name)
                if m:
                    pages.append(int(m.group(1)))
        pdf = base + "resume.pdf" if (d / "resume.pdf").is_file() else None
        return pdf, [f"{base}page-{n}.png" for n in sorted(pages)]

    def until_iso() -> Optional[str]:
        u = auth.unlocked_until()
        return u.isoformat(timespec="seconds") if u else None

    def stored_details(d: dict) -> Optional[dict]:
        try:
            x = json.loads(d["details_json"]) if d["details_json"] else None
        except ValueError:
            x = None
        return x if isinstance(x, dict) else None

    def draft_view(conn, d: dict) -> dict:
        base = rs.get_version(conn, d["base_version_id"])
        unlocked = bool(d["layout_unlocked"])
        old = (base["content"] if unlocked else _body_of(base["content"])) if base else ""
        new = d["content"] or ""
        new = new if unlocked else _body_of(new) if new else ""
        try:
            summary = json.loads(d["summary_json"] or "{}")
        except ValueError:
            summary = {}
        skipped = []
        for s in summary.get("skipped") or []:
            f = memory.get_fact(conn, s["fact_id"]) if isinstance(s.get("fact_id"), int) else None
            item = {"fact_id": s.get("fact_id"), "fact": f["fact"] if f else None,
                    "reason": s.get("reason", "")}
            if isinstance(s.get("text"), str):  # an import's skipped item quotes the source text
                item["text"] = s["text"]
            skipped.append(item)
        try:
            checks = json.loads(d["check_json"]) if d["check_json"] else None
        except ValueError:
            checks = None
        pdf, pages = files("drafts", d["id"])
        details = stored_details(d)
        has_content = d["content"] is not None
        return {
            "id": d["id"], "mode": d["mode"], "status": d["status"], "request": d["request"],
            "base_version_id": d["base_version_id"],
            "fact_ids": json.loads(d["fact_ids_json"] or "[]"), "error": d["error"],
            "retry_after": d["retry_after"], "layout_unlocked": unlocked,
            "stale": d["base_version_id"] != rs.live_id(conn),
            "checks": checks,
            "changes": changes(old, new) if has_content else [],
            "latex_diff": latex_diff(old, new) if has_content else "",
            "skipped": skipped, "title": summary.get("title"),
            "page_urls": pages if d["status"] in ("ready", "failed", "approved") else [],
            "pdf_url": pdf if d["status"] in ("ready", "failed", "approved") else None,
            "text": new, "details": details,
        }

    @bp.get("")
    def get():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            v = rs.live(conn)
            live = None
            if v is not None:
                pdf, pages = files("versions", v["id"])
                live = {"id": v["id"], "source": v["source"], "note": v["note"],
                        "created_at": v["created_at"], "pages": len(pages), "pdf_url": pdf,
                        "page_urls": pages}
            od = rs.open_draft(conn)
            return jsonify({
                "ok": True, "live": live, "is_template": rs.is_template(v),
                "needs_blocks": bool(v and not has_blocks(v["content"])), "can_undo": bool(v and rs.can_undo(v, conn)),
                "open_draft": {"id": od["id"], "status": od["status"]} if od else None,
                "backup": {"pending": resume_backup.pending(conn) if v else False,
                           "error": settings.get_value(conn, resume_backup.ERROR_KEY)},
                "unlock_until": until_iso(),
            })
        finally:
            conn.close()

    @bp.get("/source")
    def source():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            v = rs.live(conn)
            if v is None:
                return _err(NO_LIVE, 404)
            unlocked = auth.unlocked_until() is not None
            return jsonify({"ok": True, "unlocked": unlocked, "version_id": v["id"],
                            "text": v["content"] if unlocked else _body_of(v["content"])})
        finally:
            conn.close()

    @bp.post("/drafts")
    def create():
        data = body()
        mode = data.get("mode")
        if mode not in ("claude", "hand"):
            return _err("Pick With Claude or By hand.", 400)
        request_text = data.get("request") or ""
        text = data.get("text") or ""
        fact_ids = data.get("fact_ids")
        if not isinstance(request_text, str) or not isinstance(text, str):
            return _err("Bad request.", 400)
        if fact_ids is not None and (not isinstance(fact_ids, list) or not all(
                isinstance(f, int) and not isinstance(f, bool) for f in fact_ids)):
            return _err("fact_ids must be a list of fact ids.", 400)
        if len(request_text) > MAX_REQUEST:
            return _err(f"The request is longer than {MAX_REQUEST:,} characters.", 400)
        if mode == "claude" and not request_text.strip():
            return _err("Say what should change.", 400)
        if mode == "hand" and not text.strip():
            return _err("The resume text is empty.", 400)
        too_big = size_problem(text)
        if too_big:
            return _err(too_big, 400)
        base_id = data.get("base_version_id")
        if mode == "hand" and (not isinstance(base_id, int) or isinstance(base_id, bool)):
            return _err("base_version_id is required.", 400)
        session_unlocked = auth.unlocked_until() is not None
        if mode == "hand":
            # by-hand text is whole-file only if it was loaded unlocked
            unlocked = data.get("unlocked") is True
            if unlocked and not session_unlocked:
                return _err(UNLOCK_EXPIRED, 409)
        else:
            unlocked = session_unlocked
        conn = runs.connect(cfg.runs.runs_db)
        try:
            v = rs.live(conn)
            if v is None:
                return _err(NO_LIVE, 409)
            content = None
            if mode == "hand" and base_id != v["id"]:
                return _err(CHANGED, 409)
            if mode == "hand":
                content = normalize(text) if unlocked else splice(v["content"], text)
            try:
                did = rs.create_draft(conn, mode=mode, request=request_text,
                                      base_version_id=v["id"], content=content,
                                      fact_ids=fact_ids or None, layout_unlocked=unlocked,
                                      replace=data.get("replace") is True)
            except rs.Conflict as e:
                od = rs.open_draft(conn)
                return _err(str(e), 409, open_draft_id=od["id"] if od else None)
            return jsonify({"ok": True, "draft": draft_view(conn, rs.get_draft(conn, did))}), 201
        finally:
            conn.close()

    @bp.post("/import")
    def import_resume():
        """Accept a PDF (body) or {"text": ...} for the first-run import; the worker does the rest."""
        is_pdf = (request.mimetype or "") == "application/pdf"
        if is_pdf:
            if request.content_length is not None and request.content_length > ri.MAX_PDF_BYTES:
                return _err(ri.NOT_PDF, 400)
            raw = request.get_data(cache=False)
            if len(raw) > ri.MAX_PDF_BYTES or not raw.startswith(b"%PDF-"):
                return _err(ri.NOT_PDF, 400)
        else:
            text = body().get("text")
            if not isinstance(text, str):
                return _err(ri.EMPTY_TEXT, 400)
            text = ri.clean_text(text)
            if not text.strip():
                return _err(ri.EMPTY_TEXT, 400)
            if len(text) > ri.MAX_TEXT_CHARS:
                return _err(ri.TOO_LONG, 400)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if not rs.is_template(rs.live(conn)):
                return _err(ri.HAVE_RESUME, 409)
            try:
                template = (Path(cfg.repo_path) / "resume" / "template.tex").read_text(encoding="utf-8")
            except OSError:
                return _err("The starting template is missing on the server.", 500)
            rs.seed_template(conn, template)
            v = rs.live(conn)
            try:
                did = rs.create_draft(conn, mode="import", request="", base_version_id=v["id"],
                                      content=None, fact_ids=None, layout_unlocked=False,
                                      replace=request.args.get("replace") == "1", hold=True)
            except rs.Conflict as e:
                od = rs.open_draft(conn)
                return _err(str(e), 409, open_draft_id=od["id"] if od else None)
            d = ri.source_dir(cfg, did)
            name = "source.pdf" if is_pdf else "source.txt"
            try:
                d.mkdir(parents=True, exist_ok=True)
                tmp = d / (name + ".part")
                if is_pdf:
                    tmp.write_bytes(raw)
                else:
                    tmp.write_text(text, encoding="utf-8")
                tmp.replace(d / name)
            except OSError:
                rs.discard(conn, did)
                return _err("Couldn't save the resume on the server. Try again.", 500)
            # only now can the worker see it
            rs.set_draft(conn, did, expect_status="ready", status="drafting")
            return jsonify({"ok": True, "draft_id": did})
        finally:
            conn.close()

    @bp.get("/drafts/<int:did>")
    def get_draft(did: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            d = rs.get_draft(conn, did)
            if d is None:
                return _err("Draft not found.", 404)
            return jsonify({"ok": True, "draft": draft_view(conn, d)})
        finally:
            conn.close()

    @bp.put("/drafts/<int:did>/details")
    def put_details(did: int):
        data = request.get_json(silent=True)
        try:
            details = ri.check_details(data)
        except profile.ProfileError as e:
            return _err(str(e), 400, field=e.field)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            d = rs.get_draft(conn, did)
            if d is None:
                return _err("Draft not found.", 404)
            if (d["mode"] != "import" or d["status"] not in ("ready", "failed")
                    or d["content"] is None):
                return _err("This draft's details can't be changed now.", 409)
            # store and send back to the check in one write, so the PDF shows the new details
            if not rs.set_draft(conn, did, expect_status=d["status"], status="checking",
                                details_json=json.dumps(details, ensure_ascii=False),
                                check_json=None, checked_sha=None, error=None):
                return _err("This draft's details can't be changed now.", 409)
            return jsonify({"ok": True, "draft": draft_view(conn, rs.get_draft(conn, did))})
        finally:
            conn.close()

    @bp.post("/drafts/<int:did>/approve")
    def approve(did: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            d = rs.get_draft(conn, did)
            profile_data = None
            changed = False
            if d is not None and d["mode"] == "import":
                sent = body().get("details")
                stored = stored_details(d)
                saved = profile.get(conn)
                use = dict(sent if sent is not None else stored or {})
                if isinstance(saved, dict):
                    # the review block has no Sign-off field: keep the saved one (and the
                    # short name while the name is unchanged) when none is sent
                    if not str(use.get("signoff") or "").strip():
                        use["signoff"] = saved.get("signoff") or ""
                    if (not str(use.get("short_name") or "").strip()
                            and str(use.get("full_name") or "").strip() == saved.get("full_name")):
                        use["short_name"] = saved.get("short_name") or ""
                    for k in profile.FORM_FIELDS:  # the review block never shows these: keep them
                        use.setdefault(k, saved.get(k) or "")
                try:
                    profile_data = profile.validate(use)
                except profile.ProfileError as e:
                    return _err(BAD_DETAILS, 400, field=e.field)
                try:
                    stored = profile.validate(stored) if stored else stored
                except profile.ProfileError:
                    pass
                def core(d):  # only what goes on the resume decides a rebuild
                    return {k: v for k, v in d.items() if k not in profile.FORM_FIELDS} if isinstance(d, dict) else d
                changed = core(profile_data) != core(stored) or (isinstance(saved, dict) and core(profile_data) != core(saved))
            try:
                vid = rs.approve(conn, did, root=root, profile_data=profile_data)
            except rs.Conflict as e:
                return _err(str(e), 409)
            if changed:
                # the draft's PDF was drawn from other details: rebuild as the Details tab does
                settings.set_value(conn, profile.REFRESH_KEY, "1")
            return jsonify({"ok": True, "version_id": vid})
        finally:
            conn.close()

    @bp.post("/drafts/<int:did>/discard")
    def discard(did: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if not rs.discard(conn, did):
                return _err("Draft isn't open.", 409)
            return jsonify({"ok": True})
        finally:
            conn.close()

    @bp.post("/undo")
    def undo():
        expected = body().get("expected_live_id")
        if not isinstance(expected, int) or isinstance(expected, bool):
            return _err("expected_live_id is required.", 400)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            try:
                vid = rs.undo(conn, expected, root=root)
            except rs.Conflict as e:
                return _err(str(e), 409)
            return jsonify({"ok": True, "version_id": vid})
        finally:
            conn.close()

    @bp.post("/unlock")
    def unlock():
        if not auth.password_ok(str(body().get("password", ""))):
            time.sleep(1)
            # 403, not 401: the frontend treats any 401 as "session expired" and logs out
            return _err("Wrong password.", 403)
        until = auth.unlock()
        return jsonify({"ok": True, "unlock_until": until.isoformat(timespec="seconds")})

    @bp.post("/lock")
    def lock():
        auth.lock()
        return jsonify({"ok": True})

    @bp.get("/files/<kind>/<int:ident>/<name>")
    def file(kind: str, ident: int, name: str):
        if kind not in ("versions", "drafts") or not _FILE_NAME.match(name):
            return _err("not found", 404)
        path = rs.artifact_dir(root, kind, ident) / name
        if not path.is_file():
            return _err("not found", 404)
        return send_file(path, max_age=0 if kind == "drafts" else 3600)

    return bp
