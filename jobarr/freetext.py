"""Application answers: Claude's answers to a job's free-text form questions, kept per run as
`<runs_dir>/<run id>.freetext.json`, a list of
`{"question", "answer", "needs_user", "edited"}`. Stdlib only: the worker imports it."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

QUESTIONS_FILE = "form-questions.json"  # staged for the run (read-only to it)
ANSWERS_FILE = "form-answers.json"  # what the run writes
MAX_ANSWER = 5000


def path(runs_dir: str, run_id: int) -> Path:
    return Path(runs_dir) / f"{run_id}.freetext.json"


def clean(items: object) -> list:
    """Normalised entries: non-empty question, string answer, bool needs_user/edited."""
    out = []
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        q = it.get("question")
        if not isinstance(q, str) or not q.strip():
            continue
        a = it.get("answer")
        a = a.strip()[:MAX_ANSWER] if isinstance(a, str) else ""
        out.append({"question": q.strip(), "answer": a,
                    "needs_user": bool(it.get("needs_user")) or not a,
                    "edited": bool(it.get("edited"))})
    return out


def load(runs_dir: str, run_id: int) -> Optional[list]:
    try:
        data = json.loads(path(runs_dir, run_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return clean(data)


def save(runs_dir: str, run_id: int, items: list) -> None:
    dest = path(runs_dir, run_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(json.dumps(clean(items), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, dest)


def previous(conn, runs_dir: str, out_folder: str, before_id: int) -> Optional[list]:
    """The newest saved answers of an earlier run in the same out folder (a revise starts
    from them), or None."""
    rows = conn.execute("SELECT id FROM runs WHERE out_folder=? AND id<? ORDER BY id DESC",
                        (out_folder, before_id)).fetchall()
    for r in rows:
        items = load(runs_dir, r["id"])
        if items is not None:
            return items
    return None


def latest_for_job(conn, runs_dir: str, source: str, job_id: str) -> list:
    """Answers of the newest finished run for the job that has any; [] when none."""
    rows = conn.execute("SELECT id FROM runs WHERE job_ats=? AND job_id=? AND status='done'"
                        " ORDER BY id DESC", (source, job_id)).fetchall()
    for r in rows:
        items = load(runs_dir, r["id"])
        if items is not None:
            return items
    return []


def fit_length(answer: str, limit: Optional[int]) -> str:
    """Cut an over-long answer at the last sentence end, else word, within `limit`."""
    if not isinstance(limit, int) or limit <= 0 or len(answer) <= limit:
        return answer
    cut = answer[:limit]
    for mark in (". ", "! ", "? "):
        i = cut.rfind(mark)
        if i >= limit // 2:
            return cut[:i + 1].strip()
    i = cut.rfind(" ")
    return (cut[:i] if i > 0 else cut).rstrip(" ,;:")


def merge(questions: list, written: object) -> list:
    """The run's answers lined up with the staged questions: a question the run did not
    answer (or answered empty) is needs_user; extra entries it invented are dropped."""
    by_q = {}
    if isinstance(written, list):
        for it in written:
            if isinstance(it, dict) and isinstance(it.get("question"), str):
                by_q[it["question"].strip().lower()] = it
    out = []
    for q in questions:
        it = by_q.get(q["question"].strip().lower(), {})
        a = it.get("answer") if isinstance(it.get("answer"), str) else ""
        a = fit_length(a.strip(), q.get("max_length"))
        needs = bool(it.get("needs_user")) or not a
        out.append({"question": q["question"], "answer": "" if needs else a,
                    "needs_user": needs,
                    "edited": bool(q.get("edited"))})
    return out


def say(msg: str) -> None:
    print(f"worker answers: {msg}", file=sys.stderr, flush=True)
