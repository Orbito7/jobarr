"""Per-job state for the extension's picker (none / tailoring / ready /
skipped / failed, derived from the job's runs) and the tailored PDFs of a
finished run, as Jobarr trusts them: the validated result snapshot in
runs_dir, PDFs inside the run's out folder. Stdlib only; shared by the API
(to accept a send) and the agent (to upload). Mirrors the can_answer test in
api_runs for open questions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from . import runs
from .results import ResultError, validate_result


def ready_run(runs_dir: str, repo_path: str, run: dict) -> Optional[tuple[dict, Path, Path]]:
    """(validated snapshot, resume, cover) for a done run whose PDFs exist, else None."""
    if run.get("status") != "done":
        return None
    try:
        data = json.loads((Path(runs_dir) / f"{run['id']}.result.json").read_text(encoding="utf-8"))
        data = validate_result(data, kind=run["kind"], out_folder=run["out_folder"])
    except (OSError, ValueError, ResultError):
        return None
    if data.get("status") != "done":
        return None
    base = (Path(repo_path) / run["out_folder"]).resolve()
    paths = []
    for field in ("resume_pdf", "cover_pdf"):
        target = (base / data[field]).resolve()
        if target.parent != base or not target.is_file():
            return None
        paths.append(target)
    return data, paths[0], paths[1]


def run_pdfs(runs_dir: str, repo_path: str, run: dict) -> Optional[tuple[Path, Path]]:
    """(resume, cover) paths for a done run whose PDFs exist, else None."""
    ready = ready_run(runs_dir, repo_path, run)
    return (ready[1], ready[2]) if ready else None


def job_state(cfg, runs_conn, key: tuple[str, str, str]) -> dict:
    """{"state", "run_id", "open_questions", "warnings"}; run_id is the ready run when
    ready, otherwise the newest run (None when there are none). `warnings`: the ready run's
    post-run check found problems the user hasn't marked "Looks fine"."""
    rows = [dict(r) for r in runs_conn.execute(
        "SELECT * FROM runs WHERE job_ats=? AND job_company=? AND job_id=?"
        " AND archived_at IS NULL ORDER BY id DESC",
        key,
    )]
    if not rows:
        return {"state": "none", "run_id": None, "open_questions": False, "warnings": False}
    newest = rows[0]
    if any(r["status"] in ("queued", "running") for r in rows):
        return {"state": "tailoring", "run_id": newest["id"], "open_questions": False, "warnings": False}
    # the newest verdict is low fit: never offer an older ready run (it would be applied)
    if newest["status"] == "skipped":
        return {"state": "skipped", "run_id": newest["id"], "open_questions": False, "warnings": False}
    for r in rows:
        ready = ready_run(cfg.runs.runs_dir, cfg.repo_path, r)
        if ready:
            data = ready[0]
            open_q = bool(data.get("questions")) and runs.superseded_by(runs_conn, r) is None
            held = bool(data.get("warnings")) and not data.get("warnings_ok")
            return {"state": "ready", "run_id": r["id"], "open_questions": open_q, "warnings": held}
    state = "skipped" if newest["status"] == "skipped" else "failed"
    return {"state": state, "run_id": newest["id"], "open_questions": False, "warnings": False}
