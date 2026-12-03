"""Answering a run's questions and "Looks fine" on its check warnings. Shared by Jobarr's own
routes (/api/runs) and the extension's (/api/ext/runs), so both do exactly the same."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from . import run_queue, runs
from .results import ResultError, validate_result

DUPLICATE = "Already queued or running."
MAX_CHANGE_CHARS = 4000


class FollowupError(Exception):
    def __init__(self, message: str, status: int, code: Optional[str] = None):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code

    @property
    def extra(self) -> dict:
        return {"code": self.code} if self.code else {}


def _snapshot_path(cfg, run_id: int) -> Path:
    return Path(cfg.runs.runs_dir) / f"{run_id}.result.json"


def valid_snapshot(cfg, row: dict) -> tuple[Optional[dict], bool]:
    """(Jobarr's validated copy of the run's result or None, whether the file was there)."""
    try:
        data = json.loads(_snapshot_path(cfg, row["id"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, False
    if not isinstance(data, dict):
        return None, False
    try:
        return validate_result(data, kind=row["kind"], out_folder=row["out_folder"]), True
    except (ResultError, ValueError):
        return None, True


def _job_of(row: dict) -> Optional[dict]:
    if not row.get("job_ats"):
        return None
    return {"ats": row["job_ats"], "company": row["job_company"], "job_id": row["job_id"]}


def queue_answers(cfg, conn, run_id: int, given: object, change: object = None) -> int:
    """Queues the revise that folds the answers and/or a change request in (answers also feed
    Memory). `given` may be None when `change` is given. Returns its run id."""
    parent = runs.get_run(conn, run_id)
    if parent is None:
        raise FollowupError("Run not found.", 404)
    result, present = valid_snapshot(cfg, parent)
    if present and result is None:
        raise FollowupError("This run's result could not be read.", 409)
    questions = result["questions"] if result else None
    if change is not None:
        if parent["status"] != "done" or result is None or result.get("status") != "done":
            raise FollowupError("This run isn't finished.", 409)
        questions = questions or []
    elif parent["status"] != "done" or not questions:
        raise FollowupError("This run has no questions to answer.", 409)
    if (newer := runs.superseded_by(conn, parent)) is not None:
        raise FollowupError(f"Superseded by run {newer}.", 409)
    stripped = ""
    if change is not None:
        if not isinstance(change, str):
            raise FollowupError("Send the change as text.", 400)
        stripped = change.strip()
        if len(stripped) > MAX_CHANGE_CHARS:
            raise FollowupError(
                f"Keep the change request under {MAX_CHANGE_CHARS} characters.", 400)
    if given is None and change is not None:
        given = [""] * len(questions)
    if (not isinstance(given, list) or len(given) != len(questions)
            or not all(isinstance(a, str) for a in given)):
        raise FollowupError("Send one answer per question.", 400)
    pairs = [{"question": q, "answer": a.strip()} for q, a in zip(questions, given) if a.strip()]
    if not pairs and not stripped:
        raise FollowupError("Write what to change, or answer at least one question."
                            if change is not None else "Answer at least one question.", 400)
    try:
        run_queue.require_profile(cfg, conn)
    except run_queue.ProfileIncomplete as e:
        raise FollowupError(str(e), 409, "profile_incomplete") from None
    try:
        return runs.create_run(
            conn, kind="revise", inbox_relpath=parent["inbox_relpath"],
            company=parent["company"], title=parent["title"],
            job=_job_of(parent), parent_id=run_id, answers=pairs,
            footer=run_queue.parent_footer(parent), change_request=stripped or None)
    except runs.DuplicateRun:
        raise FollowupError(DUPLICATE, 409) from None


def mark_warnings_ok(cfg, row: Optional[dict]) -> None:
    """"Looks fine": the user reviewed the post-run check's warnings, so autopilot may apply
    this run. Marked in Jobarr's saved copy of the result."""
    if row is None:
        raise FollowupError("Run not found.", 404)
    data, _ = valid_snapshot(cfg, row)
    if row["status"] != "done" or data is None or data.get("status") != "done" \
            or not data.get("warnings"):
        raise FollowupError("This run has no check warnings.", 409)
    data["warnings_ok"] = True
    path = _snapshot_path(cfg, row["id"])
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def review(cfg, row: Optional[dict]) -> dict:
    """What the dock shows for a held job: its questions and the check's warnings."""
    if row is None:
        raise FollowupError("Run not found.", 404)
    data, _ = valid_snapshot(cfg, row)
    if data is None:
        raise FollowupError("This run's result could not be read.", 404)
    return {"run_id": row["id"],
            "questions": [q for q in data.get("questions") or [] if isinstance(q, str)],
            "warnings": [w for w in data.get("warnings") or [] if isinstance(w, str)],
            "warnings_ok": bool(data.get("warnings_ok"))}
