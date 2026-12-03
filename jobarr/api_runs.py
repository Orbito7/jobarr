"""`/api/runs*`: queue headless `/apply-auto` runs and follow them from the phone.

The web app only enqueues and reads; the worker process executes. Each request
opens its own runs.db connection (sqlite objects are thread-bound and Flask is
threaded) and closes it before returning.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Optional

from flask import Blueprint, jsonify, request, send_file

from . import auth, autopilot, db, history, plugin_api, plugins, posting_links, intake as intake_mod, ready as ready_mod, run_queue as rq, followups, runs, runlog, settings
from .config import Config
from .jd import store_pasted
from .results import ResultError, validate_result

RERUNNABLE = ("skipped", "failed", "canceled")
DUPLICATE = "Already queued or running."
NO_JD_REASON = "no job description, use Intake"


def _err(message: str, status: int, **extra):
    return jsonify({"ok": False, "error": message, **extra}), status


def create_runs_api(cfg: Config) -> Blueprint:
    bp = Blueprint("runs_api", __name__, url_prefix="/api/runs")
    runs_dir = Path(cfg.runs.runs_dir)
    repo = Path(cfg.repo_path).resolve()

    # ------------------------------------------------------------ helpers
    def snapshot(run_id: int) -> Optional[dict]:
        try:
            data = json.loads((runs_dir / f"{run_id}.result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def valid_snapshot(row: dict) -> tuple[Optional[dict], bool]:
        """(validated snapshot or None, whether a snapshot file was there)."""
        data = snapshot(row["id"])
        if data is None:
            return None, False
        try:
            return validate_result(data, kind=row["kind"], out_folder=row["out_folder"]), True
        except (ResultError, ValueError):
            return None, True

    def run_dict(row: dict) -> dict:
        d = dict(row)
        raw = d.pop("answers_json", None)
        d["answers"] = json.loads(raw) if raw else None
        d["result_available"] = (runs_dir / f"{d['id']}.result.json").is_file()
        return d

    def job_of(row: dict) -> Optional[dict]:
        if not row.get("job_ats"):
            return None
        return {"ats": row["job_ats"], "company": row["job_company"], "job_id": row["job_id"]}

    def relpath(path: str) -> str:
        return rq.relpath(cfg, path)

    def job_key(job: object) -> Optional[tuple]:
        if not isinstance(job, dict):
            return None
        key = tuple(job.get(k) for k in ("ats", "company", "job_id"))
        return key if all(isinstance(v, str) and v for v in key) else None

    job_active = rq.job_active

    def done_run_id(conn, key: tuple) -> Optional[int]:
        """Id of the newest done run for this job, if any. Checked over all
        runs (not just the latest) so a failed revise after a done apply
        still counts as applied."""
        row = conn.execute(
            "SELECT id FROM runs WHERE job_ats=? AND job_company=? AND job_id=?"
            " AND status='done' ORDER BY id DESC LIMIT 1", key,
        ).fetchone()
        return int(row["id"]) if row else None

    def load_job(key: tuple):
        return rq.load_job(cfg, key)

    def enqueue_new_inbox(conn, path: str, **kwargs) -> int:
        return rq.enqueue_new_inbox(cfg, conn, path, **kwargs)

    def queue_job(conn, key: tuple, row, *, force: bool, batch_id: Optional[str],
                  pasted: Optional[str] = None, asked: Optional[bool] = None):
        return rq.queue_job(cfg, conn, key, row, force=force, batch_id=batch_id,
                            pasted=pasted, asked=asked)

    def profile_missing(conn):
        """The 409 reply when the Profile isn't filled in (every route that queues a run)."""
        try:
            rq.require_profile(cfg, conn)
        except rq.ProfileIncomplete as e:
            return _err(str(e), 409, code="profile_incomplete")
        return None

    def save_for_later(key: tuple) -> bool:
        """Star a job that couldn't be prepared (no JD) so it waits in Saved.
        Never touches applied/ignored. True when the job is now saved."""
        db.set_user_status_if_untouched(cfg.db_path, *key, "interested")
        conn = db.read_conn(cfg.db_path)
        try:
            row = db.get_job(conn, *key)
        finally:
            conn.close()
        return row is not None and (row["user_status"] or "") == "interested"

    def created(conn, rid: int):
        return jsonify({"ok": True, "run": run_dict(runs.get_run(conn, rid))}), 201

    def disabled():
        return None if auth.runs_enabled() else _err("runs disabled: set JOBARR_PASSWORD", 503)

    # ------------------------------------------------------------- create
    @bp.post("")
    def create():
        if (resp := disabled()) is not None:
            return resp
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            body = {}
        sources = [k for k in ("job", "intake", "inbox") if k in body]
        if len(sources) != 1:
            return _err("Send exactly one of job, intake or inbox.", 400)
        force = bool(body.get("force"))
        asked = body.get("footer")
        if asked is not None and not isinstance(asked, bool):
            return _err("footer must be true or false.", 400)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if (resp := profile_missing(conn)) is not None:
                return resp
            if "job" in body:
                key = job_key(body["job"])
                if key is None:
                    return _err("job needs ats, company and job_id.", 400)
                pasted = None
                if "description" in body:
                    pasted = body["description"]
                    if not isinstance(pasted, str) or not pasted.strip():
                        return _err("Paste the job description to prepare it.", 400)
                row = load_job(key)
                if row is None:
                    return _err("Job not found.", 404)
                if job_active(conn, key):
                    return _err(DUPLICATE, 409)
                if not force and (done := done_run_id(conn, key)) is not None:
                    return _err(f"Already applied (run {done}). Send force to apply again.",
                                409, already_done=True, run_id=done)
                if pasted is not None:
                    pasted = pasted.strip()
                    # Cached on the job, so a later Prepare needs no paste.
                    store_pasted(cfg, row, pasted)
                rid, missing = queue_job(conn, key, row, force=force, batch_id=None,
                                         pasted=pasted, asked=asked)
                if missing is not None:
                    return jsonify({
                        "ok": False, "needs_paste": True, "job_url": row["url"],
                        "company": row["company_name"], "title": row["title"],
                        "saved": save_for_later(key),
                    }), 409
                return created(conn, rid)

            if "intake" in body:
                it = body["intake"] if isinstance(body["intake"], dict) else {}
                fields = {k: str(it.get(k) or "").strip()
                          for k in ("company", "title", "url", "description")}
                if not fields["description"]:
                    return _err("Paste the job description to apply.", 400)
                if not fields["company"] or not fields["title"]:
                    return _err("Company and role title are required.", 400)
                result = intake_mod.create_intake(
                    cfg, company=fields["company"], title=fields["title"],
                    url=fields["url"], jd_text=fields["description"], source="manual",
                )
                rid = enqueue_new_inbox(
                    conn, result.path, created=not result.reused, kind="apply",
                    company=fields["company"], title=fields["title"], force=force,
                    footer=rq.footer_for(cfg, conn, job_ats=None, asked=asked),
                )
                return created(conn, rid)

            given = body["inbox"]
            inbox_dir = Path(cfg.inbox_dir).resolve()
            path = (repo / given).resolve() if isinstance(given, str) and given else None
            if path is None or not path.is_relative_to(inbox_dir) or not path.is_file():
                return _err("inbox must be an existing file in the jobs inbox.", 400)
            header = intake_mod.read_header(str(path))
            rid = runs.create_run(
                conn, kind="apply", inbox_relpath=relpath(str(path)),
                company=header.get("company") or path.stem,
                title=header.get("title") or path.stem, force=force,
                footer=rq.footer_for(cfg, conn, job_ats=None, asked=asked),
            )
            return created(conn, rid)
        except runs.DuplicateRun:
            return _err(DUPLICATE, 409)
        finally:
            conn.close()

    @bp.post("/batch")
    def batch():
        if (resp := disabled()) is not None:
            return resp
        body = request.get_json(silent=True)
        jobs = body.get("jobs") if isinstance(body, dict) else None
        if not isinstance(jobs, list) or not jobs:
            return _err("Send a non-empty jobs list.", 400)
        force = bool(body.get("force"))
        batch_id = uuid.uuid4().hex[:8]
        made, excluded = [], []
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if (resp := profile_missing(conn)) is not None:
                return resp
            for job in jobs:
                key = job_key(job)
                row = load_job(key) if key else None
                if row is None:
                    excluded.append({"job": job, "title": "", "company": "",
                                     "reason": "job not found"})
                    continue
                entry = {"job": job, "title": row["title"], "company": row["company_name"]}
                if job_active(conn, key):
                    excluded.append({**entry, "reason": "already queued"})
                    continue
                if not force and done_run_id(conn, key) is not None:
                    excluded.append({**entry, "reason": "already done"})
                    continue
                try:
                    rid, missing = queue_job(conn, key, row, force=force, batch_id=batch_id)
                except runs.DuplicateRun:
                    excluded.append({**entry, "reason": "already queued"})
                    continue
                if missing is not None:
                    excluded.append({**entry, "reason": NO_JD_REASON,
                                     "saved": save_for_later(key)})
                    continue
                made.append(run_dict(runs.get_run(conn, rid)))
        finally:
            conn.close()
        return jsonify({"ok": True, "batch_id": batch_id, "runs": made,
                        "excluded": excluded}), 201

    # --------------------------------------------------------------- read
    @bp.get("")
    def list_():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            limit = min(max(request.args.get("limit", 100, type=int), 1), 1000)
            rows = runs.list_runs(conn, batch_id=request.args.get("batch") or None,
                                  limit=limit + 1, q=request.args.get("q") or None)
            has_more = len(rows) > limit
            rows = rows[:limit]
            worker = {**runs.get_worker_state(conn),
                      "concurrency": settings.get_concurrency(conn, cfg.runs.concurrency)}
            reg = plugins.current()
            # jobs whose ready run waits for answers (autopilot won't apply them until then)
            needs = autopilot.needs_answers(cfg, conn, registry=reg)
            # jobs autopilot handed to the user or gave up on
            attention = autopilot.attention(cfg, conn, registry=reg)
            # finished jobs the user still applies to by hand (handed-back ones move here)
            ready = ready_mod.ready_to_apply(cfg, conn)
        finally:
            conn.close()
        listed = {(r["source"], r["job_id"]) for r in ready}
        attention = [a for a in attention if (a["source"], a["job_id"]) not in listed]
        why = history.reasons(cfg.db_path, rows)
        urls = posting_links.run_urls(cfg, rows)
        return jsonify({"runs": [{**run_dict(r), "history": why[r["id"]],
                                  "posting_url": urls[r["id"]]} for r in rows],
                        "has_more": has_more, "worker": worker,
                        "needs_answers": needs, "autopilot_attention": attention,
                        "ready_to_apply": ready})

    def fetch(run_id: int) -> Optional[dict]:
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return runs.get_run(conn, run_id)
        finally:
            conn.close()

    def source_ref(row: dict) -> dict:
        """The run's source (its job's ats, None for a pasted job) and, when that source is a
        loaded adapter, the job's short reference for the copy action."""
        source = row.get("job_ats")
        loaded = plugins.current().get(source) if source else None
        job = plugin_api.get_job(cfg, source, row["job_id"]) if loaded is not None else None
        return {"source": source, "ref": plugins.describe(loaded, job)["ref"]}

    @bp.get("/<int:run_id>")
    def detail(run_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            row = runs.get_run(conn, run_id)
            newer = runs.superseded_by(conn, row) if row is not None else None
        finally:
            conn.close()
        if row is None:
            return _err("Run not found.", 404)
        result, _ = valid_snapshot(row)
        questions = result["questions"] if result else None
        return jsonify({
            "run": {**run_dict(row), "posting_url": posting_links.run_urls(cfg, [row])[row["id"]],
                    **source_ref(row)},
            "result": result,
            "can_rerun": row["status"] in RERUNNABLE and newer is None,
            "can_answer": row["status"] == "done" and isinstance(questions, list)
            and bool(questions) and newer is None,
            "can_change": row["status"] == "done" and result is not None
            and result.get("status") == "done" and newer is None,
            "superseded_by": newer,
        })

    @bp.get("/<int:run_id>/log")
    def log(run_id: int):
        row = fetch(run_id)
        if row is None:
            return _err("Run not found.", 404)
        after = request.args.get("after", 0, type=int)
        lines, nxt = runlog.read_log(str(runs_dir / f"{run_id}.jsonl"), max(after, 0))
        return jsonify({"lines": lines, "next": nxt,
                        "done": row["status"] not in ("queued", "running")})

    @bp.get("/<int:run_id>/files/<which>")
    def files(run_id: int, which: str):
        row = fetch(run_id)
        if which not in ("resume", "cover") or row is None:
            return _err("not found", 404)
        data, _ = valid_snapshot(row)
        if data is None or data["status"] != "done":
            return _err("not found", 404)
        name = data[f"{which}_pdf"]
        base = (repo / row["out_folder"]).resolve()
        target = (base / name).resolve()
        if target.parent != base or not target.is_file():
            return _err("not found", 404)
        return send_file(target, mimetype="application/pdf", as_attachment=False,
                         download_name=name)

    # -------------------------------------------------------- follow-ups
    @bp.post("/<int:run_id>/answers")
    def answers(run_id: int):
        if (resp := disabled()) is not None:
            return resp
        body = request.get_json(silent=True)
        given = body.get("answers") if isinstance(body, dict) else None
        change = body.get("change") if isinstance(body, dict) else None
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return created(conn, followups.queue_answers(cfg, conn, run_id, given, change))
        except followups.FollowupError as e:
            return _err(e.message, e.status, **e.extra)
        finally:
            conn.close()

    @bp.post("/<int:run_id>/warnings-ok")
    def warnings_ok(run_id: int):
        """"Looks fine": the user reviewed the post-run check's warnings, so autopilot may
        apply this run. Marked in Jobarr's saved copy of the result."""
        if (resp := disabled()) is not None:
            return resp
        conn = runs.connect(cfg.runs.runs_db)
        try:
            row = runs.get_run(conn, run_id)
        finally:
            conn.close()
        try:
            followups.mark_warnings_ok(cfg, row)
        except followups.FollowupError as e:
            return _err(e.message, e.status, **e.extra)
        return jsonify({"ok": True})

    @bp.post("/<int:run_id>/rerun")
    def rerun(run_id: int):
        if (resp := disabled()) is not None:
            return resp
        conn = runs.connect(cfg.runs.runs_db)
        try:
            parent = runs.get_run(conn, run_id)
            if parent is None:
                return _err("Run not found.", 404)
            if parent["status"] not in RERUNNABLE:
                return _err("Only skipped, failed or canceled runs can be rerun.", 409)
            newer = runs.superseded_by(conn, parent)
            if newer is not None:
                # a rerun recompiles in the same out folder: it would overwrite that run's PDFs
                return _err(f"A newer run (run {newer}) already replaced this one. "
                            "Open that run instead.", 409, superseded_by=newer)
            if (resp := profile_missing(conn)) is not None:
                return resp
            raw = parent["answers_json"]
            rid = runs.create_run(
                conn, kind=parent["kind"], inbox_relpath=parent["inbox_relpath"],
                company=parent["company"], title=parent["title"], job=job_of(parent),
                force=True if parent["status"] == "skipped" else bool(parent["force"]),
                answers=json.loads(raw) if raw else None, parent_id=parent["parent_id"],
                footer=rq.parent_footer(parent), change_request=parent["change_request"],
            )
            return created(conn, rid)
        except runs.DuplicateRun:
            return _err(DUPLICATE, 409)
        finally:
            conn.close()

    @bp.post("/<int:run_id>/cancel")
    def cancel(run_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if runs.get_run(conn, run_id) is None:
                return _err("Run not found.", 404)
            if not runs.cancel_run(conn, run_id):
                return _err("Only queued runs can be canceled.", 409)
            return jsonify({"ok": True, "run": run_dict(runs.get_run(conn, run_id))})
        finally:
            conn.close()

    return bp
