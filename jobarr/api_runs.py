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

from . import run_jd, answer_memory, auth, autopilot, db, feedlink, freetext, history, plugin_api, plugins, posting_links, intake as intake_mod, ready as ready_mod, run_queue as rq, followups, runs, runlog, settings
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

    def tracked(auto_rows: dict, row: dict) -> bool:
        """Autopilot is actively working this run's job (Sent or held up, not applied or
        ignored): its runs stay on the page until autopilot is stopped."""
        if not row.get("job_ats") or not row.get("job_id"):
            return False
        auto = auto_rows.get((row["job_ats"], row["job_id"]))
        if auto is None or auto["status"] not in ("pending", "held_up"):
            return False
        job = plugin_api.get_job(cfg, row["job_ats"], row["job_id"])
        return job is None or job.get("user_status") not in ("applied", "ignored")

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
                        "reason": missing.reason,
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
            removed = request.args.get("archived") == "1"
            rows = runs.list_runs(conn, batch_id=request.args.get("batch") or None,
                                  limit=limit + 1, q=request.args.get("q") or None,
                                  archived=removed)
            has_more = len(rows) > limit
            rows = rows[:limit]
            worker = {**runs.get_worker_state(conn),
                      "concurrency": settings.get_concurrency(conn, cfg.runs.concurrency)}
            reg = plugins.current()
            auto_rows = autopilot.rows(conn)
            tracked_ids = {r["id"] for r in rows if r["status"] in runs.ARCHIVABLE and tracked(auto_rows, r)}
            # jobs whose ready run waits for answers (autopilot won't apply them until then)
            # (the removed view is just the removed runs: no board lists)
            needs = [] if removed else autopilot.needs_answers(cfg, conn, registry=reg)
            # jobs autopilot will apply to on its own (queued, tailoring or waiting to retry)
            queued = [] if removed else autopilot.queued(cfg, conn, registry=reg)
            # jobs autopilot handed to the user or gave up on
            attention = [] if removed else autopilot.attention(cfg, conn, registry=reg)
            # finished jobs the user still applies to by hand (handed-back ones move here)
            ready = [] if removed else ready_mod.ready_to_apply(cfg, conn)
            ap_limit = None if removed else autopilot.limit_state(conn)
        finally:
            conn.close()
        listed = {(r["source"], r["job_id"]) for r in ready}
        attention = [a for a in attention if (a["source"], a["job_id"]) not in listed]
        why = history.reasons(cfg.db_path, rows)
        urls = posting_links.run_urls(cfg, rows)
        return jsonify({"runs": [{**run_dict(r), "history": why[r["id"]],
                                  "posting_url": urls[r["id"]],
                                  "autopilot_tracked": r["id"] in tracked_ids} for r in rows],
                        "has_more": has_more, "worker": worker,
                        "needs_answers": needs, "autopilot_queued": queued,
                        "autopilot_attention": attention,
                        "ready_to_apply": ready, "autopilot_limit": ap_limit})

    def fetch(run_id: int) -> Optional[dict]:
        conn = runs.connect(cfg.runs.runs_db)
        try:
            return runs.get_run(conn, run_id)
        finally:
            conn.close()

    def apply_source(loaded, job) -> Optional[str]:
        """The apply source (autopilot) the job belongs to: its own source, or for a feed job
        whose posting is on Greenhouse, Lever or Ashby, that board."""
        if loaded is None:
            return None
        if plugins.is_apply(loaded):
            return loaded.key
        target = feedlink.target_for(job.get("url")) if job else None
        board = plugins.current().get(target["ats"]) if target else None
        return board.key if board is not None and plugins.is_apply(board) else None

    def source_ref(row: dict) -> dict:
        """The run's source (its job's ats, None for a pasted job) and, when that source is a
        loaded adapter, the job's short reference for the copy action, its user status and (for an
        apply source) its autopilot status."""
        source = row.get("job_ats")
        loaded = plugins.current().get(source) if source else None
        job = plugin_api.get_job(cfg, source, row["job_id"]) if loaded is not None else None
        link = plugins.apply_url(loaded, job)
        out = {"source": source, "ref": plugins.describe(loaded, job)["ref"],
               "apply_source": apply_source(loaded, job),
               "apply_url": link,
               "user_status": (job.get("user_status") or "") if job else None, "autoapply": None,
               "autoapply_step": None, "autoapply_state": None, "autoapply_label": None,
               "autoapply_retry_at": None, "applied_at": None, "held_questions": [],
               "autoapply_progress": None, "autopilot_tracked": False}
        if row.get("job_ats") and row.get("job_id") and row["status"] in runs.ARCHIVABLE:
            conn = runs.connect(cfg.runs.runs_db)
            try:
                out["autopilot_tracked"] = tracked(autopilot.rows(conn), row)
            finally:
                conn.close()
        if job is not None and plugins.is_apply(loaded):
            conn = runs.connect(cfg.runs.runs_db)
            try:
                autorow = autopilot.get_row(conn, source, row["job_id"])
            finally:
                conn.close()
            out["autoapply"] = autorow["status"] if autorow else None
            out["autoapply_step"] = autorow["held_step"] if autorow else None
            out["autoapply_progress"] = None
            if autorow:
                # why autopilot is (or isn't) applying now: the What's next card reads this
                conn = runs.connect(cfg.runs.runs_db)
                try:
                    qs = autopilot.queue_state(cfg, conn, source, row["job_id"])
                finally:
                    conn.close()
                if qs and (qs["state"] in autopilot.QUEUED_STATES
                           or autorow["held_step"] == autopilot.SUBMIT_LOCK_STEP):
                    out["autoapply_progress"] = autopilot.progress_of(autorow)
                if qs:
                    out["autoapply_state"] = qs["state"]
                    out["autoapply_label"] = qs["label"]
                    out["autoapply_retry_at"] = qs["retry_at"]
                if autorow["status"] == "applied":
                    out["applied_at"] = autorow["updated_at"]
            held = autopilot.held_questions(autorow)
            if held:
                conn = runs.connect(cfg.runs.runs_db)
                try:
                    saved = freetext.latest_for_job(conn, str(runs_dir), source, row["job_id"])
                finally:
                    conn.close()
                have = {answer_memory._key(i["question"]) for i in saved
                        if i["answer"].strip() and not i["needs_user"]}
                out["held_questions"] = [q for q in held
                                         if answer_memory._key(q["question"]) not in have]
        return out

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

    @bp.get("/<int:run_id>/application-answers")
    def get_application_answers(run_id: int):
        if fetch(run_id) is None:
            return _err("Run not found.", 404)
        items = freetext.load(str(runs_dir), run_id)
        return jsonify({"ok": True, "answers": items or []})

    @bp.put("/<int:run_id>/application-answers")
    def put_application_answers(run_id: int):
        """Save edits: body {"answers": [{"question", "answer"}]}. A question the run has is
        changed (an empty answer turns it back into "you'll answer this one"); one it doesn't
        have yet (a question the live form asked) is added, user-written, when the answer is
        not empty."""
        if (resp := disabled()) is not None:
            return resp
        if fetch(run_id) is None:
            return _err("Run not found.", 404)
        body = request.get_json(silent=True)
        given = body.get("answers") if isinstance(body, dict) else None
        if not isinstance(given, list):
            return _err("Send an answers list.", 400)
        edits = {}
        for g in given:
            if not isinstance(g, dict) or not isinstance(g.get("question"), str) \
                    or not isinstance(g.get("answer"), str):
                return _err("Each answer needs a question and an answer, both text.", 400)
            if len(g["answer"]) > freetext.MAX_ANSWER:
                return _err(f"An answer can be at most {freetext.MAX_ANSWER} characters.", 400)
            if len(g["question"].strip()) > 500:
                return _err("A question can be at most 500 characters.", 400)
            edits[g["question"].strip()] = g["answer"].strip()
        items = freetext.load(str(runs_dir), run_id)
        if items is None:
            if not any(edits.values()):
                return _err("This run has no application answers.", 404)
            items = []
        changed = []
        known = {it["question"] for it in items}
        for q, a in edits.items():
            if q and a and q not in known and len(items) < 100:
                new = {"question": q, "answer": a, "needs_user": False, "edited": True}
                items.append(new)
                changed.append(new)
        for it in items:
            if it["question"] in edits and edits[it["question"]] != it["answer"]:
                it["answer"] = edits[it["question"]]
                it["edited"] = True
                it["needs_user"] = not it["answer"]
                changed.append(it)
        freetext.save(str(runs_dir), run_id, items)
        if any(it["answer"] for it in changed):
            conn = runs.connect(cfg.runs.runs_db)
            try:
                for it in changed:
                    if it["answer"]:
                        answer_memory.remember(conn, it["question"], it["answer"], f"answer:{run_id}")
            finally:
                conn.close()
        return jsonify({"ok": True, "answers": freetext.load(str(runs_dir), run_id)})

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

    # ------------------------------------------------- the run's description
    def jd_target(conn, run_id: int):
        """(run, None) when the run's description may be read; (None, error reply) otherwise."""
        run = runs.get_run(conn, run_id)
        if run is None:
            return None, _err("Run not found.", 404)
        return run, None

    def jd_writable(conn, run: dict):
        """None when the description may change; an error reply while a run uses it."""
        if (other := run_jd.busy(conn, run)) is not None:
            return _err("The description can't change while the run is queued or running.", 409,
                        busy_run=other)
        return None

    def cache_pasted(run: dict, text: str) -> None:
        """Keep the job's pasted cache the same as the run's text, so a new Prepare uses it."""
        if not (run["job_ats"] and run["job_company"] and run["job_id"]):
            return
        jconn = db.read_conn(cfg.db_path)
        try:
            row = db.get_job(jconn, run["job_ats"], run["job_company"], run["job_id"])
        finally:
            jconn.close()
        if row is not None:
            store_pasted(cfg, row, text)

    def jd_reply(conn, run: dict):
        try:
            out = run_jd.read(cfg, run)
        except run_jd.JdError as e:
            return _err(e.message, e.status)
        return jsonify({"ok": True, **out, "max_chars": run_jd.MAX_CHARS,
                        "can_edit": run_jd.busy(conn, run) is None})

    @bp.get("/<int:run_id>/description")
    def get_description(run_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            run, bad = jd_target(conn, run_id)
            if bad is not None:
                return bad
            return jd_reply(conn, run)
        finally:
            conn.close()

    @bp.put("/<int:run_id>/description")
    def put_description(run_id: int):
        if (resp := disabled()) is not None:
            return resp
        body = request.get_json(silent=True)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            run, bad = jd_target(conn, run_id)
            if bad is not None:
                return bad
            if (bad := jd_writable(conn, run)) is not None:
                return bad
            try:
                text = run_jd.replace(cfg, run, body.get("text") if isinstance(body, dict) else None)
            except run_jd.JdError as e:
                return _err(e.message, e.status)
            cache_pasted(run, text)
            return jd_reply(conn, run)
        finally:
            conn.close()

    @bp.post("/<int:run_id>/description/undo")
    def undo_description(run_id: int):
        if (resp := disabled()) is not None:
            return resp
        conn = runs.connect(cfg.runs.runs_db)
        try:
            run, bad = jd_target(conn, run_id)
            if bad is not None:
                return bad
            if (bad := jd_writable(conn, run)) is not None:
                return bad
            try:
                text = run_jd.undo(cfg, run)
            except run_jd.JdError as e:
                return _err(e.message, e.status)
            cache_pasted(run, text)
            return jd_reply(conn, run)
        finally:
            conn.close()

    @bp.post("/<int:run_id>/cancel")
    def cancel(run_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if runs.get_run(conn, run_id) is None:
                return _err("Run not found.", 404)
            outcome = runs.cancel_run(conn, run_id)
            if outcome is None:
                return _err("Only queued or running runs can be canceled.", 409)
            body = {"ok": True, "run": run_dict(runs.get_run(conn, run_id))}
            if outcome == "stopping":
                body["stopping"] = True
                return jsonify(body), 202
            return jsonify(body)
        finally:
            conn.close()

    @bp.post("/<int:run_id>/archive")
    def archive(run_id: int):
        """Remove a failed, canceled or skipped run from Runs. Undo is the reply's `undo` URL."""
        conn = runs.connect(cfg.runs.runs_db)
        try:
            row = runs.get_run(conn, run_id)
            if row is None:
                return _err("Run not found.", 404)
            undo = f"/api/runs/{run_id}/unarchive"
            if row["archived_at"]:
                return jsonify({"ok": True, "run": run_dict(row), "undo": undo})
            if row["status"] in ("queued", "running"):
                return _err("This run is still active. Cancel it first, then remove it.", 409)
            if row["status"] not in runs.ARCHIVABLE:
                return _err("A finished run holds your resume and cover letter, so it can't be "
                            "removed from Runs.", 409)
            if row["job_ats"] and row["job_id"]:
                if tracked(autopilot.rows(conn), row):
                    return _err("Stop autopilot for this job first, then remove this run.", 409)
                if row["status"] == "skipped" and conn.execute(
                        "SELECT 1 FROM runs WHERE job_ats=? AND job_company=? AND job_id=?"
                        " AND status='done' AND archived_at IS NULL AND id<?",
                        (row["job_ats"], row["job_company"], row["job_id"], run_id)).fetchone():
                    return _err("An earlier run of this job finished. Removing this skip would "
                                "make that one ready to apply again.", 409)
            runs.archive_run(conn, run_id)
            return jsonify({"ok": True, "run": run_dict(runs.get_run(conn, run_id)), "undo": undo})
        finally:
            conn.close()

    @bp.post("/<int:run_id>/unarchive")
    def unarchive(run_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if runs.get_run(conn, run_id) is None:
                return _err("Run not found.", 404)
            runs.archive_run(conn, run_id, archived=False)  # already back: fine
            return jsonify({"ok": True, "run": run_dict(runs.get_run(conn, run_id))})
        finally:
            conn.close()

    return bp
