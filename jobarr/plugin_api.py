"""The whole list of Jobarr things a plug-in may call. These names are the promise;
anything else in Jobarr may change without notice. Imports only the standard library
and light Jobarr modules at load: the worker has no Flask or feed, so anything that
needs them is imported inside the function."""

from __future__ import annotations

import json
import sqlite3
from typing import Optional

from . import jobstate, plugins, profile as _profile, runs as _runs
from .plugins import PluginError
from .html_text import strip_html
from .job_model import Job, PartialFetch
from .http import HttpError, get_json, get_text, post_json

__all__ = [
    "PluginError", "get_job", "job_state", "run_pdfs", "get_run", "profile",
    "doc_prefix", "set_job_status", "connect", "import_autopilot_rows",
    "settings", "config", "current_run", "remember_answer",
    "Job", "PartialFetch", "get_json", "get_text", "post_json", "HttpError", "strip_html",
]


def config():
    """The Config this process loaded adapters with (for routes and settings paths)."""
    cfg = plugins.current().cfg
    if cfg is None:
        raise RuntimeError("adapters are not loaded yet")
    return cfg


def settings(key: str) -> dict:
    """The adapter's own settings: config `adapters.<key>`, else a top-level section
    named <key>. {} when it has none or is not loaded."""
    loaded = plugins.current().get(key)
    return dict(loaded.settings) if loaded else {}


def get_job(cfg, source: str, job_id: str) -> Optional[dict]:
    """The stored job (Jobarr's jobs row, `raw` parsed) with `extra` set to what the
    adapter kept under raw[source] ({} when none); None when unknown."""
    try:
        conn = sqlite3.connect(f"file:{cfg.db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM jobs WHERE ats=? AND job_id=?",
                           (source, job_id)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    d = dict(row)
    try:
        raw = json.loads(d.get("raw") or "{}")
    except ValueError:
        raw = {}
    d["raw"] = raw if isinstance(raw, dict) else {}
    extra = d["raw"].get(source)
    d["extra"] = extra if isinstance(extra, dict) else {}
    return d


def connect(cfg) -> sqlite3.Connection:
    """A connection to jobhub's DB (jobhub.db) for the adapter's own tables."""
    return _runs.connect(cfg.runs.runs_db)


def job_state(cfg, key: tuple[str, str, str]) -> dict:
    """{"state", "run_id", "open_questions", "warnings"} for (ats, company, job_id)."""
    conn = connect(cfg)
    try:
        return jobstate.job_state(cfg, conn, key)
    finally:
        conn.close()


def run_pdfs(cfg, run: dict):
    """(resume, cover) paths for a done run whose PDFs exist, else None."""
    return jobstate.run_pdfs(cfg.runs.runs_dir, cfg.repo_path, run)


def current_run(cfg, run: dict) -> bool:
    """Whether `run` is its job's current run, so its files may be served: no newer run for
    the same out folder is live or done (a revise rewrites that folder), and job_state names
    this run."""
    conn = connect(cfg)
    try:
        if _runs.superseded_by(conn, run) is not None:
            return False
        key = (run["job_ats"], run["job_company"], run["job_id"])
        return jobstate.job_state(cfg, conn, key)["run_id"] == run["id"]
    finally:
        conn.close()


def get_run(cfg, run_id: int) -> Optional[dict]:
    conn = connect(cfg)
    try:
        return _runs.get_run(conn, run_id)
    finally:
        conn.close()


def profile(cfg) -> Optional[dict]:
    """The saved Profile (read only), or None."""
    conn = connect(cfg)
    try:
        return _profile.get(conn)
    finally:
        conn.close()


def doc_prefix(cfg) -> str:
    """The document-name prefix: the Profile's short name, else "". (An adapter with a
    `doc_prefix` setting of its own uses that first; core's download names do too.)"""
    conn = connect(cfg)
    try:
        return _profile.doc_prefix(conn)
    finally:
        conn.close()


def set_job_status(cfg, ats: str, company: str, job_id: str, value: str,
                   via: str = "mark_applied") -> str:
    """Set a job's user_status (the one write path). Returns the status it had before."""
    from . import jobstatus  # lazy: it reaches jobwatch
    return jobstatus.set_job_status(cfg, ats, company, job_id, value, via)


def import_autopilot_rows(conn, source: str, rows) -> int:
    """For an adapter bringing queue rows in from an older table of its own: each dict has
    that table's columns (`posting_id` or `job_id`, requested_at, status, updated_at,
    last_error, retry_at, attempts, held_step). A row already queued for (source, job_id)
    is left as it is. Runs in the caller's transaction; returns how many were inserted."""
    from . import autopilot  # lazy: autopilot reads jobs through get_job above
    return autopilot.import_rows(conn, source, rows)


def remember_answer(cfg, question: str, answer: str, source: str = "answer:dock") -> str:
    """Keep a user's own answer to an application question as a memory fact (topic
    `answers`) so later runs can reuse it. Sensitive questions are skipped. Returns
    "added", "updated", "same" or "skipped"."""
    from . import answer_memory  # lazy: keep plug-in load light
    conn = connect(cfg)
    try:
        return answer_memory.remember(conn, question, answer, source)
    finally:
        conn.close()
