"""`/api/ext/*`: the browser extension's routes, for any loaded plug-in that has `ingest` (docs/plugins.md).

Routes that concern a job carry the source (the adapter's key) in the path:
`/api/ext/<source>/postings|jobs|ready|queue...`, and the adapter's own routes are mounted at
`/api/ext/<source>/x/`. A source with no loaded adapter answers 503, never 404: the extension
resends a report after a 503 but drops one that got a 404. `/api/ext/runs/<id>/...` answer
only for a run whose source is an extension source.

Authenticated by `JOBARR_EXTENSION_KEY` (or the older `JOBHUB_EXTENSION_KEY`) as a bearer token, not the login cookie, so the
extension's background script needs no session; the check covers the adapter's routes too.
Each request opens its own jobhub.db connection and closes it before returning. Replies that
name a job carry `job_id` and, beside it with the same value, `posting_id` (the older name the
extension still reads).
"""

from __future__ import annotations

import hmac
import importlib
import inspect
import json
import logging
import sqlite3
from datetime import date, datetime, timezone

from flask import Blueprint, jsonify, request, send_file

from . import autopilot, env, ext_contract, followups, freetext, plugin_api, plugins, profile, run_queue, runs, settings
from .api_autopilot import requeue_response
from .config import Config
from .jobstate import job_state, run_pdfs
from .jobstatus import set_job_status
from .logutil import log_action
from .names import file_stem

MAX_BODY = 3 * 1024 * 1024
API_VERSION = ext_contract.API  # the extension API contract (ext_contract.py)

log = logging.getLogger("jobarr.api_extension")


def _err(message: str, code: int):
    return jsonify({"ok": False, "error": message}), code


def _no_adapter(source: str):
    return _err(f'No adapter loaded for "{source}".', 503)


def _no_extension(loaded):
    return _err(f"{loaded.label} takes no jobs from the extension.", 404)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _valid_job(job) -> bool:
    if not isinstance(job, dict):
        return False
    if not all(isinstance(job.get(k), str) and job[k].strip()
               for k in ("job_id", "company", "title")):
        return False
    return all(job.get(k) is None or isinstance(job[k], str)
               for k in ("organization", "url", "description", "location")) \
        and (job.get("extra") is None or isinstance(job["extra"], dict))


def save_job(cfg: Config, source: str, job: dict) -> bool:
    """Upsert what an adapter's `ingest` returned as a jobs row (ats=<source>), always
    announced (notified=1: the feed's shared webhook must never post it). A new row gets every
    field; an existing one (by (ats, job_id)) keeps its company slug, company_name, url,
    posted_at and first_seen, takes the new title, the new location when not blank, and the
    new description; `extra` is shallow-merged into raw[<source>], other raw keys are kept.
    Returns True when a row was inserted."""
    jid = job["job_id"].strip()
    extra = job.get("extra") or {}
    description = job.get("description") or ""
    location = (job.get("location") or "").strip()
    now = _now()
    conn = sqlite3.connect(cfg.db_path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            cur = conn.execute("SELECT raw, location FROM jobs WHERE ats=? AND job_id=?",
                               (source, jid)).fetchone()
            if cur is None:
                raw = {"description": description, source: dict(extra)}
                conn.execute(
                    "INSERT INTO jobs (ats, company, company_name, job_id, title, location,"
                    " url, posted_at, raw, first_seen, last_seen, status, notified)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,'active',1)",
                    (source, job["company"].strip(), (job.get("organization") or "").strip(),
                     jid, job["title"].strip(), location, (job.get("url") or "").strip(),
                     date.today().isoformat(), json.dumps(raw), now, now))
            else:
                try:
                    raw = json.loads(cur["raw"] or "{}")
                except (ValueError, TypeError):
                    raw = {}
                raw = raw if isinstance(raw, dict) else {}
                mine = raw.get(source)
                raw[source] = {**(mine if isinstance(mine, dict) else {}), **extra}
                raw["description"] = description
                conn.execute(
                    "UPDATE jobs SET last_seen=?, status='active', notified=1, title=?,"
                    " location=?, raw=? WHERE ats=? AND job_id=?",
                    (now, job["title"].strip(), location or cur["location"], json.dumps(raw),
                     source, jid))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return cur is None


def _download_name(cfg: Config, conn, loaded, stored, which: str) -> str:
    """<prefix>Resume<stem>.pdf / <prefix>CoverLetter<stem>.pdf, as the documents are named
    on the site (doc_names' names without a version suffix)."""
    if not stored:
        return f"{which}.pdf"
    title = stored.get("title") or ""
    try:
        title = plugins.call(loaded, "clean_title", title, default=title) or title
    except Exception:  # noqa: BLE001 - a bad clean_title only costs the nicer name
        pass
    stem = file_stem(stored.get("company_name") or "", title) or "OrgRole"
    word = "Resume" if which == "resume" else "CoverLetter"
    # the adapter's own `doc_prefix` setting, as it names the documents on its site
    prefix = str(((loaded.settings if loaded else None) or {}).get("doc_prefix") or "")
    return f"{prefix or profile.doc_prefix(conn)}{word}{stem}.pdf"


def _ingest_for(loaded):
    """The `ingest` of the plug-in itself, else of its companion."""
    fn = getattr(loaded.plugin, "ingest", None)
    if not callable(fn) and loaded.companion is not None:
        fn = getattr(loaded.companion.plugin, "ingest", None)
    return fn


def _takes_source(fn) -> bool:
    """Whether `fn` accepts a `source` keyword (a companion serves several built-in sources)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "source" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _mount_web(bp: Blueprint, reg) -> None:
    """Each loaded adapter's `web.blueprint(core)` at /<key>/x. An adapter with no `web`
    module has no routes; one whose `web` fails stays loaded, with the reason in errors."""
    for loaded in reg.all():
        if not loaded.package:
            continue
        name = f"{loaded.package}.web"
        try:
            web = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name == name:
                continue
            reg.errors.append({"name": loaded.key, "reason": f"Web routes failed: {e}"})
            continue
        except Exception as e:  # noqa: BLE001 - Jobarr still starts
            reg.errors.append({"name": loaded.key,
                               "reason": f"Web routes failed: {type(e).__name__}: {e}"})
            continue
        make = getattr(web, "blueprint", None)
        if not callable(make):
            continue
        try:
            bp.register_blueprint(make(plugin_api), url_prefix=f"/{loaded.key}/x",
                                  name=f"x_{loaded.key}")
        except Exception as e:  # noqa: BLE001 - Jobarr still starts
            reg.errors.append({"name": loaded.key,
                               "reason": f"Web routes failed: {type(e).__name__}: {e}"})
            log.warning("adapter %s web routes not mounted: %s", loaded.key, e)


def create_extension_api(cfg: Config, reg=None) -> Blueprint:
    reg = reg if reg is not None else plugins.current()
    bp = Blueprint("ext_api", __name__, url_prefix="/api/ext")

    @bp.before_request
    def _check_key():
        # This key is the only protection for these routes, which queue runs
        # even when JOBHUB_PASSWORD is unset.
        key = env.get("EXTENSION_KEY", "")
        if not key:
            return _err("Extension key isn't set on the server.", 503)
        header = request.headers.get("Authorization", "")
        given = header[7:] if header.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(given.encode(), key.encode()):
            return _err("Extension key rejected.", 401)
        return None

    def _refuse(source: str):
        """The reply for a source that can't use these routes, else None: 503 when nothing is
        loaded under the key (the extension resends), 404 for a plug-in without `ingest`."""
        loaded = reg.get(source)
        if loaded is None:
            return _no_adapter(source)
        return None if plugins.is_extension(loaded) else _no_extension(loaded)

    @bp.get("/ping")
    def ping():
        conn = runs.connect(cfg.runs.runs_db)
        try:
            ap = {"submit_when_ready": settings.get_submit_mode(conn),
                  "daily_limit": settings.get_daily_limit(conn)}
        finally:
            conn.close()
        return jsonify({"ok": True, "api": API_VERSION, "features": list(ext_contract.FEATURES),
                        "sources": [x.key for x in reg.extension_sources()],
                        "autopilot_settings": ap})

    # ------------------------------------------------------------ source-scoped
    @bp.post("/<source>/postings")
    def send_posting(source: str):
        loaded = reg.get(source)
        if loaded is None:
            return _no_adapter(source)
        if not plugins.is_extension(loaded):
            return _no_extension(loaded)
        if not plugins.enabled(cfg, source, loaded):
            return _err(f"{loaded.label} is turned off in Jobarr's Settings. "
                        "Turn it on, then send the posting again.", 409)
        if (request.content_length or 0) > MAX_BODY + 4096:
            return _err("Posting is too large.", 413)
        try:
            payload = request.get_json(silent=True)
            ingest = _ingest_for(loaded)
            job = ingest(payload, source=source) if _takes_source(ingest) else ingest(payload)
        except plugins.PluginError as e:
            return _err(str(e), e.status)
        except Exception as e:  # noqa: BLE001 - an adapter bug is a reply, not a crash
            log.warning("adapter %s ingest failed: %s: %s", source, type(e).__name__, e)
            log_action(cfg.log_path, "ext_send", f"{source} ingest failed: {type(e).__name__}")
            return _err(f"The {loaded.label} adapter couldn't read this.", 500)
        if not _valid_job(job):
            log_action(cfg.log_path, "ext_send", f"{source} ingest returned a bad job")
            return _err(f"The {loaded.label} adapter returned a job Jobarr can't store.", 500)
        jid = job["job_id"].strip()
        inserted = save_job(cfg, source, job)
        # Key from the stored row: an older row may carry a different slug.
        stored = plugin_api.get_job(cfg, source, jid)
        key = (source, stored["company"], jid)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            state = job_state(cfg, conn, key)
            sent = False
            if state["state"] in ("none", "failed") and not run_queue.job_active(conn, key):
                row = run_queue.load_job(cfg, key)
                try:
                    rid, missing = run_queue.queue_job(cfg, conn, key, row, force=False,
                                                       batch_id=None)
                except runs.DuplicateRun:
                    rid, missing = None, None  # an overlapping send queued it first
                except run_queue.ProfileIncomplete as e:
                    log_action(cfg.log_path, "ext_send", f"{source}/{jid} new={inserted} no profile")
                    return jsonify({"ok": False, "error": str(e), "code": "profile_incomplete"}), 409
                if missing is not None:
                    log_action(cfg.log_path, "ext_send",
                               f"{source}/{jid} new={inserted} no description")
                    return _err("Jobarr couldn't read a description from this posting.", 409)
                sent = rid is not None
                state = job_state(cfg, conn, key)
            # every Send also means "apply when ready" unless the
            # adapter only brings jobs in
            requested_at = None
            if plugins.is_apply(loaded):
                requested_at = autopilot.request_apply(conn, source, jid)
            log_action(cfg.log_path, "ext_send",
                       f"{source}/{jid} new={inserted} sent={sent} state={state['state']}")
        finally:
            conn.close()
        return jsonify({
            "ok": True, "job_id": jid, "posting_id": jid, "title": job["title"].strip(),
            "organization": (job.get("organization") or "").strip(), "sent": sent, "state": state,
            "requested_at": requested_at,
        })

    @bp.get("/<source>/jobs")
    def jobs_status(source: str):
        refused = _refuse(source)
        if refused is not None:
            return refused
        ids = [i.strip() for i in request.args.get("ids", "").split(",") if i.strip()]
        if len(ids) > 200:
            return _err("Too many ids.", 400)
        out = {}
        conn = runs.connect(cfg.runs.runs_db)
        try:
            for jid in ids:
                stored = plugin_api.get_job(cfg, source, jid)
                if stored is not None:
                    out[jid] = {**job_state(cfg, conn, (source, stored["company"], jid)),
                                "queue": autopilot.queue_state(cfg, conn, source, jid)}
        finally:
            conn.close()
        return jsonify({"ok": True, "jobs": out})

    @bp.get("/<source>/ready")
    def ready_jobs(source: str):
        refused = _refuse(source)
        if refused is not None:
            return refused
        conn = runs.connect(cfg.runs.runs_db)
        try:
            keys = conn.execute(
                "SELECT job_company, job_id FROM runs WHERE job_ats=? AND archived_at IS NULL"
                " GROUP BY job_company, job_id"
                " ORDER BY MAX(id) DESC", (source,)).fetchall()
            out = []
            for k in keys:
                if len(out) >= 30:
                    break
                stored = plugin_api.get_job(cfg, source, k["job_id"])
                if stored is None:
                    continue
                out.append({
                    "job_id": k["job_id"], "posting_id": k["job_id"], "title": stored["title"],
                    "organization": stored["company_name"],
                    "user_status": stored.get("user_status"),
                    "state": job_state(cfg, conn, (source, k["job_company"], k["job_id"])),
                })
        finally:
            conn.close()
        return jsonify({"ok": True, "jobs": out})

    @bp.get("/<source>/answers/<job_id>")
    def job_answers(source: str, job_id: str):
        """The application answers of the job's newest finished run, for the extension to
        paste into the form: answered questions only (needs_user and empty ones left out)."""
        refused = _refuse(source)
        if refused is not None:
            return refused
        conn = runs.connect(cfg.runs.runs_db)
        try:
            items = freetext.latest_for_job(conn, cfg.runs.runs_dir, source, job_id)
        finally:
            conn.close()
        return jsonify({"ok": True, "answers": [
            {"question": i["question"], "answer": i["answer"]}
            for i in items if not i["needs_user"] and i["answer"].strip()]})

    @bp.get("/<source>/queue")
    def autopilot_queue(source: str):
        refused = _refuse(source)
        if refused is not None:
            return refused
        skip = [i.strip() for i in request.args.get("skip", "").split(",") if i.strip()]
        if len(skip) > 200:
            return _err("Too many ids.", 400)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            view = autopilot.queue_view(cfg, conn, source, frozenset(skip))
        finally:
            conn.close()
        return jsonify({"ok": True, **view})

    @bp.post("/<source>/queue/<job_id>/claim")
    def autopilot_claim(source: str, job_id: str):
        """Just before Submit: atomically claims a pending job (held up, "submit unconfirmed"),
        so a second client or profile can't submit it too. 409 with the reason when refused."""
        refused = _refuse(source)
        if refused is not None:
            return refused
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        run_id, stamp = body.get("run_id"), body.get("requested_at")
        if not isinstance(run_id, int) or isinstance(run_id, bool) \
                or not isinstance(stamp, str) or not stamp:
            return _err("Bad request.", 400)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            ok, reason = autopilot.claim(conn, cfg, source, job_id, run_id, stamp, reg)
        finally:
            conn.close()
        log_action(cfg.log_path, "ext_autopilot",
                   f"{source}/{job_id} claim {'ok' if ok else 'refused: ' + reason}")
        if not ok:
            return _err(reason, 409)
        return jsonify({"ok": True, "source": source, "job_id": job_id, "run_id": run_id})

    @bp.post("/<source>/queue/<job_id>/progress")
    def autopilot_progress(source: str, job_id: str):
        """Live progress while the extension applies: `{"step": str, "detail": str}`. Cheap,
        idempotent, no event row. 404 unknown job, 409 when the job isn't pending or claimed."""
        refused = _refuse(source)
        if refused is not None:
            return refused
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        step, detail = body.get("step"), body.get("detail", "")
        if not isinstance(step, str) or not step.strip() \
                or len(step) > autopilot.MAX_PROGRESS_STEP \
                or not isinstance(detail, str) or len(detail) > autopilot.MAX_PROGRESS_DETAIL:
            return _err("Bad request.", 400)
        if plugin_api.get_job(cfg, source, job_id) is None:
            return _err("Not found.", 404)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            row = autopilot.get_row(conn, source, job_id)
            if row is None:
                return _err("Not found.", 404)
            if not autopilot.set_progress(conn, source, job_id, step, detail):
                return _err("Autopilot is not applying this job.", 409)
        finally:
            conn.close()
        return jsonify({"ok": True})

    @bp.post("/<source>/queue/<job_id>/requeue")
    def autopilot_requeue(source: str, job_id: str):
        refused = _refuse(source)
        if refused is not None:
            return refused
        return requeue_response(cfg, source, job_id, "ext_autopilot")

    # The dock's Remove (and its Undo): the same as the Runs page's Remove, the job is marked
    # Ignored and autopilot leaves it alone; Undo clears the mark, so a held-up job is held up
    # again (never queued to apply, which could build a second package).
    @bp.post("/<source>/queue/<job_id>/ignore")
    def autopilot_ignore(source: str, job_id: str):
        refused = _refuse(source)
        if refused is not None:
            return refused
        body = request.get_json(silent=True)
        ignored = body.get("ignored") if isinstance(body, dict) else None
        if not isinstance(ignored, bool):
            return _err("Bad request.", 400)
        stored = plugin_api.get_job(cfg, source, job_id)
        if stored is None:
            return _err("Not found.", 404)
        value = "ignored" if ignored else ""
        set_job_status(cfg, source, stored["company"], job_id, value, via="ext_dock")
        return jsonify({"ok": True, "user_status": value})

    @bp.post("/<source>/queue/<job_id>")
    def autopilot_result(source: str, job_id: str):
        refused = _refuse(source)
        if refused is not None:
            return refused
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        result, error, final = body.get("result"), body.get("error"), body.get("final", False)
        stamp, step = body.get("requested_at"), body.get("step")
        if result not in ("applied", "failed", "cancelled", "held_up", "handed_off") \
                or (error is not None and not isinstance(error, str)) or not isinstance(final, bool) \
                or (stamp is not None and not isinstance(stamp, str)) \
                or (step is not None and (not isinstance(step, str) or len(step) > 40)):
            return _err("Bad request.", 400)
        questions = autopilot.clean_questions(body.get("questions"))
        if questions is None:
            return _err("Bad request.", 400)
        if result == "handed_off":  # extension 0.1.x: the same as held up
            result = "held_up"
        ids = {"job_id": job_id, "posting_id": job_id}
        stored = plugin_api.get_job(cfg, source, job_id)
        if stored is None:
            if result == "applied":
                return _err("Not found.", 404)
            # cancels and hand-offs from manual flows: nothing to withdraw
            return jsonify({"ok": True, **ids, "status": None})
        conn = runs.connect(cfg.runs.runs_db)
        try:
            withdraws = result in ("cancelled", "held_up") or (result == "failed" and final)
            if withdraws and autopilot.stale(autopilot.get_row(conn, source, job_id), stamp):
                # sent before the user's latest Send: that Send wins
                log_action(cfg.log_path, "ext_autopilot",
                           f"{source}/{job_id} {result} ignored (stale)")
                return jsonify({"ok": True, **ids, "ignored": True,
                                "status": autopilot.get_row(conn, source, job_id)["status"]})
            if result == "applied":
                autopilot.set_applied(conn, source, job_id)
            elif result == "failed":
                autopilot.set_failed(conn, source, job_id, error or "stopped", final=final)
            elif result == "held_up":
                autopilot.set_held_up(conn, source, job_id, error or "held up", step, questions)
            else:
                autopilot.set_cancelled(conn, source, job_id)
            row = autopilot.get_row(conn, source, job_id)
        finally:
            conn.close()
        if result == "applied":
            set_job_status(cfg, source, stored["company"], job_id, "applied", via="autopilot")
        log_action(cfg.log_path, "ext_autopilot",
                   f"{source}/{job_id} {result}{' final' if final else ''} {(error or '')[:200]}".rstrip())
        return jsonify({"ok": True, **ids, "status": row["status"] if row else None})

    # ------------------------------------------------------------ the adapter's own routes
    _mount_web(bp, reg)

    # Reached only when no adapter route matched: an unloaded source (503, so a report is
    # resent), or a path the loaded adapter doesn't have (404).
    @bp.route("/<source>/x", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    @bp.route("/<source>/x/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def adapter_fallback(source: str, rest: str = ""):
        if reg.get(source) is None:
            return _no_adapter(source)
        return _err("Not found.", 404)

    # ------------------------------------------------------------ follow-ups from the dock
    def adapter_run(conn, run_id: int):
        """The run, when its source is an extension source (never a feed job's run)."""
        row = runs.get_run(conn, run_id)
        loaded = reg.get(row.get("job_ats") or "") if row is not None else None
        return row if loaded is not None and plugins.is_extension(loaded) else None

    @bp.get("/runs/<int:run_id>/review")
    def run_review(run_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            row = adapter_run(conn, run_id)
        finally:
            conn.close()
        try:
            return jsonify({"ok": True, **followups.review(cfg, row)})
        except followups.FollowupError as e:
            return _err(e.message, e.status)

    @bp.post("/runs/<int:run_id>/answers")
    def run_answers(run_id: int):
        body = request.get_json(silent=True)
        given = body.get("answers") if isinstance(body, dict) else None
        conn = runs.connect(cfg.runs.runs_db)
        try:
            if adapter_run(conn, run_id) is None:
                return _err("Run not found.", 404)
            rid = followups.queue_answers(cfg, conn, run_id, given)
        except followups.FollowupError as e:
            return _err(e.message, e.status)
        finally:
            conn.close()
        log_action(cfg.log_path, "ext_answers", f"run {run_id} -> revise {rid}")
        return jsonify({"ok": True, "run_id": rid}), 201

    @bp.post("/runs/<int:run_id>/warnings-ok")
    def run_warnings_ok(run_id: int):
        conn = runs.connect(cfg.runs.runs_db)
        try:
            row = adapter_run(conn, run_id)
        finally:
            conn.close()
        try:
            followups.mark_warnings_ok(cfg, row)
        except followups.FollowupError as e:
            return _err(e.message, e.status)
        log_action(cfg.log_path, "ext_warnings_ok", f"run {run_id}")
        return jsonify({"ok": True})

    @bp.get("/runs/<int:run_id>/files/<which>")
    def run_file(run_id: int, which: str):
        if which not in ("resume", "cover"):
            return _err("Not found.", 404)
        conn = runs.connect(cfg.runs.runs_db)
        try:
            run = adapter_run(conn, run_id)
            if run is None:
                return _err("Not found.", 404)
            # A revise rewrites the shared out folder: only the job's current run may be served.
            if not plugin_api.current_run(cfg, run):
                return _err("Not ready yet.", 409)
            stored = plugin_api.get_job(cfg, run["job_ats"], run["job_id"])
            filename = _download_name(cfg, conn, reg.get(run["job_ats"]), stored, which)
        finally:
            conn.close()
        pdfs = run_pdfs(cfg.runs.runs_dir, cfg.repo_path, run)
        if pdfs is None:
            return _err("Not found.", 404)
        return send_file(pdfs[0 if which == "resume" else 1], mimetype="application/pdf",
                         as_attachment=True, download_name=filename)

    return bp
