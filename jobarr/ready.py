"""Ready to apply: jobs with finished PDFs that the user still has to apply to by hand.

A job is listed when its run is ready (done, PDFs on disk), it isn't marked applied or
ignored, and autopilot won't apply to it: a job autopilot has no row for, or one that was
stopped or handed back. Jobs still in autopilot's queue (pending), claimed by the extension
for a submit, or applied by it are left
out, whatever their source.
"""

from __future__ import annotations

import sqlite3

from . import autopilot, db, plugins
from .jobstate import job_state

# autopilot is (or was) applying to these itself
_AUTOPILOT_OWNS = ("pending", "applied")
_DONE_WITH = ("applied", "ignored")


def ready_to_apply(cfg, runs_conn: sqlite3.Connection, limit: int = 100) -> list[dict]:
    """Newest first: {run_id, ats, source, company, job_id, ref, title, company_name, url,
    posting_id, fit, finished_at, open_questions, autoapply, last_error, autopilot_ready}. `ref` and
    `posting_id` (the same as job_id, kept until the screens move) only for a job whose
    source is a loaded extension source."""
    rows = autopilot.rows(runs_conn)
    registry = plugins.current()
    keys = runs_conn.execute(
        "SELECT job_ats, job_company, job_id FROM runs WHERE job_ats IS NOT NULL"
        " AND job_company IS NOT NULL AND job_id IS NOT NULL AND archived_at IS NULL"
        " GROUP BY job_ats, job_company, job_id ORDER BY MAX(id) DESC LIMIT ?", (limit,),
    ).fetchall()
    jobs = db.read_conn(cfg.db_path)
    try:
        out = []
        for k in keys:
            key = (k["job_ats"], k["job_company"], k["job_id"])
            job = db.get_job(jobs, *key)
            if job is None or job["user_status"] in _DONE_WITH:
                continue
            auto = rows.get((key[0], key[2]))
            if auto and (auto["status"] in _AUTOPILOT_OWNS or autopilot.is_claimed(auto)):
                continue
            state = job_state(cfg, runs_conn, key)
            if state["state"] != "ready":
                continue
            run = runs_conn.execute("SELECT fit, finished_at FROM runs WHERE id=?",
                                    (state["run_id"],)).fetchone()
            loaded = registry.get(key[0])
            from .api import _board_info  # late: api imports a lot
            _, ap_ready = _board_info(job, loaded, plugins.apply_url(loaded, job), registry)
            out.append({
                "run_id": state["run_id"], "ats": key[0], "source": key[0], "company": key[1],
                "job_id": key[2], "ref": plugins.describe(loaded, job)["ref"],
                "title": job["title"], "company_name": job["company_name"], "url": job["url"],
                "posting_id": key[2] if loaded is not None and plugins.is_extension(loaded) else None,
                "fit": run["fit"], "finished_at": run["finished_at"],
                "open_questions": state["open_questions"],
                "autoapply": auto["status"] if auto else None,
                "last_error": auto["last_error"] if auto else None,
                "held_questions": autopilot.held_questions(auto),
                "autopilot_ready": ap_ready,
            })
        return out
    finally:
        jobs.close()

