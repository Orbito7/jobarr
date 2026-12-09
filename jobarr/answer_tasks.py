"""Answers-only step: Claude's answers to a job's free-text application questions, written
after the fact for a job whose newest finished run has none (a run made before answers existed,
or before the job's questions could be fetched). Stdlib only: the worker imports it.

One small task per job, in `answer_tasks` (jobarr.db), made by `ensure` the first time autopilot
holds a ready job that lacks answers. While the task is active (pending or running, and younger
than MAX_WAIT) autopilot treats the job like a tailoring one ("Writing answers") and does not hand
it to the extension. The worker (`AnswerJobs`) fetches the questions (nothing is asked of Claude
when there are none), asks Claude once with every tool denied, and saves the result as the run's
`<id>.freetext.json`, which the extension's answers endpoint already serves. A failed or
limit-hit task releases the job; nothing here ever blocks it for good. Nothing is deleted: an
existing answers file is never overwritten."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from . import form_questions, freetext, memory, memory_routing, memory_tidy, profile, runs
from .jobstate import job_state, ready_run
from .locks import manual_session_active
from .runfiles import AVAILABILITY_FACTS

PROMPT_FILE = "answers.md"
MAX_WAIT = timedelta(minutes=20)  # a task older than this no longer holds the job
MAX_TEXT = 60000  # characters of each input file put in the prompt
ACTIVE = ("pending", "running")
LABEL = "Writing answers"

_TABLE = """
CREATE TABLE IF NOT EXISTS answer_tasks (
    source TEXT NOT NULL,
    job_id TEXT NOT NULL,
    run_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','running','done','failed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error TEXT,
    PRIMARY KEY (source, job_id)
)"""


class AnswersError(ValueError):
    """The step could not finish; the message is stored as the task's error."""


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_TABLE)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _parse(ts: Optional[str]) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(ts or "")
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def get(conn: sqlite3.Connection, source: str, job_id: str) -> Optional[dict]:
    ensure_table(conn)
    r = conn.execute("SELECT * FROM answer_tasks WHERE source=? AND job_id=?",
                     (source, job_id)).fetchone()
    return dict(r) if r else None


def is_active(task: Optional[dict], now: Optional[datetime] = None) -> bool:
    """Whether the task still holds its job: pending or running, and not older than MAX_WAIT
    (a dead worker or a long usage-limit wait never blocks a job for good)."""
    if not task or task["status"] not in ACTIVE:
        return False
    made = _parse(task["created_at"])
    return made is None or (now or _now()) - made < MAX_WAIT


def active(conn: sqlite3.Connection, source: str, job_id: str,
           now: Optional[datetime] = None) -> bool:
    return is_active(get(conn, source, job_id), now)


def _set(conn: sqlite3.Connection, source: str, job_id: str, status: str,
         error: Optional[str] = None) -> None:
    conn.execute("UPDATE answer_tasks SET status=?, error=?, updated_at=? WHERE source=? AND job_id=?",
                 (status, (error or None) and error[:300], _iso(_now()), source, job_id))


def ensure(cfg, conn: sqlite3.Connection, source: str, job_id: str, company: str) -> bool:
    """Queue the answers-only task for a job autopilot holds, when it is ready (a finished run
    with its PDFs), that run has no saved answers, and nobody has made a task for the job yet.
    True when a task was made now. Cheap: one query once a task exists. No network (the worker
    fetches the questions). Never raises."""
    try:
        if source not in form_questions.SUPPORTED or not company:
            return False
        ensure_table(conn)
        if get(conn, source, job_id) is not None:
            return False
        js = job_state(cfg, conn, (source, company, job_id))
        if js["state"] != "ready" or js["run_id"] is None:
            return False
        if freetext.load(cfg.runs.runs_dir, js["run_id"]) is not None:
            return False
        own = not conn.in_transaction
        if own:
            conn.execute("BEGIN IMMEDIATE")
        try:
            made = False
            if get(conn, source, job_id) is None:
                now = _iso(_now())
                conn.execute("INSERT INTO answer_tasks (source, job_id, run_id, status, created_at,"
                             " updated_at) VALUES (?,?,?,'pending',?,?)",
                             (source, job_id, js["run_id"], now, now))
                made = True
            if own:
                conn.execute("COMMIT")
            return made
        except BaseException:
            if own and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    except Exception as e:  # noqa: BLE001 - answers are a bonus, never block the queue
        print(f"answer tasks: {e}", file=sys.stderr, flush=True)
        return False


def release_all(conn: sqlite3.Connection, error: str) -> int:
    """Fail every active task (the usage limit: the questions are left for the user)."""
    ensure_table(conn)
    cur = conn.execute("UPDATE answer_tasks SET status='failed', error=?, updated_at=?"
                       " WHERE status IN ('pending','running')", (error, _iso(_now())))
    return cur.rowcount


def recover(conn: sqlite3.Connection) -> int:
    """At worker start: a task left running by a stopped worker is pending again."""
    ensure_table(conn)
    return conn.execute("UPDATE answer_tasks SET status='pending', updated_at=?"
                        " WHERE status='running'", (_iso(_now()),)).rowcount


# ------------------------------------------------------------------ the prompt and its answer
def load_template(cfg) -> str:
    here = Path(__file__).resolve().parent.parent / "workflow" / "prompts" / PROMPT_FILE
    for p in (Path(cfg.repo_path) / "prompts" / PROMPT_FILE, here):
        try:
            return p.read_text(encoding="utf-8")
        except OSError:
            continue
    raise AnswersError("answers.md prompt not found")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:MAX_TEXT]
    except OSError:
        return ""


def _inputs(cfg, run: dict) -> dict:
    """The tailored resume (.tex), cover letter (.md) and posting text of a finished run."""
    out_dir = Path(cfg.repo_path) / run["out_folder"]
    resume = cover = ""
    ready = ready_run(cfg.runs.runs_dir, cfg.repo_path, run)
    if ready:
        resume = _read(ready[1].with_suffix(".tex"))
        cover = _read(ready[2].with_suffix(".md")) or _read(ready[2].with_suffix(".tex"))
    posting = _read(out_dir / "jd.txt") or _read(Path(cfg.repo_path) / (run.get("inbox_relpath") or ""))
    return {"resume": resume, "cover": cover, "posting": posting}


def build_prompt(template: str, *, questions: list, prof: dict, memory_md: str, files: dict) -> str:
    facts = {k: prof[k] for k in AVAILABILITY_FACTS if isinstance(prof.get(k), str) and prof[k].strip()}
    values = {
        "QUESTIONS_JSON": json.dumps([{"question": q["question"]} for q in questions],
                                     indent=2, ensure_ascii=False),
        "PROFILE_JSON": json.dumps({"full_name": prof.get("full_name", ""), **facts},
                                   indent=2, ensure_ascii=False),
        "MEMORY_MD": memory_md, "RESUME_TEX": files["resume"], "COVER_TEXT": files["cover"],
        "POSTING_TEXT": files["posting"],
    }
    # one pass over the template, so a placeholder inside an input is never expanded
    return re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: values.get(m.group(1), m.group(0)), template)


def extract_list(text: object) -> list:
    """The JSON list in Claude's answer (a code fence or words around it are tolerated)."""
    if not isinstance(text, str):
        raise AnswersError("no answer")
    t = re.sub(r"```(?:json)?", "", text)
    a, b = t.find("["), t.rfind("]")
    if a < 0 or b <= a:
        raise AnswersError("the answer has no JSON list")
    try:
        data = json.loads(t[a:b + 1])
    except ValueError as e:
        raise AnswersError(f"the answer is not valid JSON ({e})") from None
    if not isinstance(data, list):
        raise AnswersError("the answer is not a JSON list")
    return data


def _no_dashes(items: list) -> list:
    out = []
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("answer"), str):
            it = {**it, "answer": it["answer"].replace(" — ", ", ").replace("—", ", ")}
        out.append(it)
    return out


def answer_task(cfg, conn: sqlite3.Connection, task: dict,
                runner: Callable[[str], str]) -> str:
    """Do one task: "done" (answers saved), "none" (no questions to answer, or the run
    already has answers), or raises AnswersError / memory_tidy.LimitHit / TidyError."""
    run = runs.get_run(conn, task["run_id"])
    if run is None or run["status"] != "done":
        raise AnswersError("the run is gone")
    if freetext.load(cfg.runs.runs_dir, run["id"]) is not None:
        return "none"
    prof = profile.get(conn) or {}
    found = form_questions.fetch(run["job_ats"], run["job_company"], run["job_id"],
                                 availability=bool((prof.get("start_date") or "").strip()))
    if not found:
        return "none"
    staged = [{"question": q["question"], "answer": "", "needs_user": False, "edited": False}
              for q in found]
    today = _now().date().isoformat()
    files = _inputs(cfg, run)
    try:
        memory_md = memory_routing.render(memory.list_facts(conn), today, jd_text=files["posting"],
                                          questions=[q["question"] for q in found])
    except Exception:  # noqa: BLE001 - a memory problem must never block this
        memory_md = memory.render_markdown([], today)
    prompt = build_prompt(load_template(cfg), questions=staged, prof=prof,
                          memory_md=memory_md, files=files)
    written = _no_dashes(extract_list(runner(prompt)))
    merged = freetext.merge(staged, written)
    if freetext.load(cfg.runs.runs_dir, run["id"]) is not None:
        return "none"  # saved meanwhile (a new run, the user): never overwrite
    freetext.save(cfg.runs.runs_dir, run["id"], merged)
    return "done"


# ------------------------------------------------------------------ the worker's side
class AnswerJobs:
    """One answers-only task at a time in a background thread, ticked by the main loop. Waits
    out the usage limit and manual sessions by holding off; on the limit it releases the jobs."""

    def __init__(self, cfg, *, runner_factory: Callable[[], Callable[[str], str]], pool=None,
                 manual_lock: str = "", say: Callable[[str], None] = lambda m: None):
        self.cfg = cfg
        self.runner_factory = runner_factory
        self.pool = pool
        self.manual_lock = manual_lock
        self.say = say
        self._thread: Optional[threading.Thread] = None

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def join(self, timeout: float) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _limit_waiting(self) -> bool:
        until = getattr(self.pool, "limit_until", None)
        return until is not None and _now() < until

    def tick(self, conn: sqlite3.Connection) -> Optional[str]:
        """Start the next pending task in the background. Returns "started", "limit" (the
        waiting tasks were released) or None."""
        ensure_table(conn)
        if self.busy():
            return None
        row = conn.execute("SELECT * FROM answer_tasks WHERE status='pending'"
                           " ORDER BY created_at, source, job_id LIMIT 1").fetchone()
        if row is None:
            return None
        if self._limit_waiting():
            release_all(conn, "Claude usage limit: the questions are left for you")
            return "limit"
        if self.manual_lock and manual_session_active(self.manual_lock):
            return None
        task = dict(row)
        self._thread = threading.Thread(target=self._work, args=(task,), daemon=True,
                                        name="answers")
        self._thread.start()
        return "started"

    def _work(self, task: dict) -> None:
        conn = None
        key = (task["source"], task["job_id"])
        try:
            conn = runs.connect(self.cfg.runs.runs_db)
            ensure_table(conn)
            conn.execute("UPDATE answer_tasks SET status='running', updated_at=?"
                         " WHERE source=? AND job_id=? AND status='pending'", (_iso(_now()), *key))
            try:
                how = answer_task(self.cfg, conn, task, self.runner_factory())
                _set(conn, *key, "done")
                self.say(f"answers {key[0]}/{key[1]}: {how}")
            except memory_tidy.LimitHit as e:
                hit = getattr(self.pool, "_hit_limit", None)
                if hit is not None:
                    hit(e.when)
                _set(conn, *key, "failed", "Claude usage limit: the questions are left for you")
                self.say(f"answers {key[0]}/{key[1]}: usage limit")
            except (AnswersError, memory_tidy.TidyError, OSError) as e:
                _set(conn, *key, "failed", str(e))
                self.say(f"answers {key[0]}/{key[1]} failed: {e}")
        except Exception as e:  # noqa: BLE001 - a thread must never die silently
            self.say(f"answers error: {e}")
            if conn is not None:
                try:
                    _set(conn, *key, "failed", f"crashed: {e}")
                except Exception:  # noqa: BLE001
                    pass
        finally:
            if conn is not None:
                conn.close()
