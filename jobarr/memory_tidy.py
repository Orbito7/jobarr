"""Memory tidy: an automatic consolidation pass over the facts. Stdlib only (the worker runs it).

When memory grows past TIDY_MAX_FACTS facts or TIDY_MAX_CHARS characters, the worker (idle, no
usage limit, at most once a day) asks Claude to propose merges of duplicates, shorter rewrites and
archives of stale facts. The proposal is strict JSON, validated here, and applied by adding new
facts and ARCHIVING the old ones (source "tidy"); nothing is hard-deleted. Every pass is logged in
`memory_tidy` with before/after so `undo` can put it back. Facts the user created or edited in the
last PROTECT_DAYS days are only ever merged when they are exact duplicates of each other.

The web app cannot run Claude, so "Tidy now" only sets a request flag (`request`); the worker
picks it up the next time it is idle.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from . import agent_guard, memory, procutil, runs, settings, usage_limit

TIDY_MAX_FACTS = 60
TIDY_MAX_CHARS = 12000
TIDY_INTERVAL = timedelta(days=1)
PROTECT_DAYS = 7
MIN_KEEP_FRACTION = 0.4  # a proposal that leaves fewer active facts than this share is rejected
MAX_PROMPT_FACTS = 400
KEY_LAST = "memory_tidy_last"        # when the last automatic or requested pass started
KEY_REQUEST = "memory_tidy_request"  # set by "Tidy now"; the worker clears it
KEY_ERROR = "memory_tidy_error"      # why the last pass changed nothing
PROMPT_FILE = "memory-tidy.md"

_TABLE = """
CREATE TABLE IF NOT EXISTS memory_tidy (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    merged INTEGER NOT NULL,
    rewritten INTEGER NOT NULL,
    archived INTEGER NOT NULL,
    changes_json TEXT NOT NULL,
    added_ids_json TEXT NOT NULL,
    archived_ids_json TEXT NOT NULL,
    undone_at TEXT
)"""


class TidyError(ValueError):
    """The proposal could not be used. The message is shown as-is."""


class LimitHit(Exception):
    """Claude's usage limit; `when` is the reset time (UTC)."""

    def __init__(self, when: datetime):
        super().__init__("usage limit")
        self.when = when


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_TABLE)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ triggers
def over_threshold(facts: list) -> bool:
    return len(facts) > TIDY_MAX_FACTS or sum(len(f["fact"]) for f in facts) > TIDY_MAX_CHARS


def _parse(ts: Optional[str]) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(ts or "")
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def requested(conn: sqlite3.Connection) -> bool:
    return bool(settings.get_value(conn, KEY_REQUEST))


def request(conn: sqlite3.Connection) -> None:
    settings.set_value(conn, KEY_REQUEST, _now().isoformat(timespec="seconds"))


def due(conn: sqlite3.Connection, now: Optional[datetime] = None) -> Optional[str]:
    """"requested" (Tidy now), "auto" (memory grew and no pass in the last day), or None.
    Says nothing about whether the worker is idle: the caller checks that."""
    facts = memory.list_facts(conn)
    if requested(conn):
        return "requested" if len(facts) >= 2 else None
    if not over_threshold(facts):
        return None
    last = _parse(settings.get_value(conn, KEY_LAST))
    if last is not None and (now or _now()) - last < TIDY_INTERVAL:
        return None
    return "auto"


# ------------------------------------------------------------------ proposal
def _protected(f: dict, now: datetime) -> bool:
    if f["source"] != "manual":
        return False
    upd = _parse(f["updated_at"])
    return upd is not None and now - upd < timedelta(days=PROTECT_DAYS)


def build_prompt(template: str, facts: list, now: Optional[datetime] = None) -> str:
    now = now or _now()
    lines = []
    for f in facts[:MAX_PROMPT_FACTS]:
        item = {"id": f["id"], "topic": f["topic"], "fact": f["fact"],
                "updated": f["updated_at"][:10]}
        if _protected(f, now):
            item["protected"] = True
        lines.append(json.dumps(item, ensure_ascii=False))
    return template.replace("{{FACTS_JSON}}", "\n".join(lines))


def load_template(cfg) -> str:
    here = Path(__file__).resolve().parent.parent / "workflow" / "prompts" / PROMPT_FILE
    for p in (Path(cfg.repo_path) / "prompts" / PROMPT_FILE, here):
        try:
            return p.read_text(encoding="utf-8")
        except OSError:
            continue
    raise TidyError("memory-tidy.md prompt not found")


def extract_json(text: str) -> dict:
    """The JSON object in Claude's answer (a code fence or stray words around it are tolerated)."""
    if not isinstance(text, str):
        raise TidyError("no answer")
    t = re.sub(r"```(?:json)?", "", text)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise TidyError("the answer has no JSON object")
    try:
        data = json.loads(t[a:b + 1])
    except ValueError as e:
        raise TidyError(f"the answer is not valid JSON ({e})") from None
    if not isinstance(data, dict):
        raise TidyError("the answer is not a JSON object")
    return data


def _id(v: object) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def validate(data: dict, facts: list, now: Optional[datetime] = None) -> dict:
    """The usable part of a proposal: {"merge": [...], "rewrite": [...], "archive": [...]}.
    Raises TidyError for a proposal that is unusable as a whole (wrong shape, or it would leave
    too few facts). A single bad change is dropped and counted in `dropped`."""
    now = now or _now()
    by_id = {f["id"]: f for f in facts}
    used: set = set()
    out: dict = {"merge": [], "rewrite": [], "archive": [], "dropped": 0}
    for key in ("merge", "rewrite", "archive"):
        if not isinstance(data.get(key, []), list):
            raise TidyError(f'"{key}" must be a list')

    for m in data.get("merge", []):
        try:
            ids = [_id(i) for i in m["ids"]]
            if len(ids) < 2 or None in ids or len(set(ids)) != len(ids) \
                    or any(i not in by_id or i in used for i in ids):
                raise ValueError
            olds = [by_id[i] for i in ids]
            text = memory._check_fact(m["fact"])
            topic = memory._check_topic(m.get("topic") or olds[0]["topic"])
            if any(_protected(o, now) for o in olds) and len({memory._norm(o["fact"]) for o in olds}) > 1:
                raise ValueError
        except (KeyError, TypeError, ValueError, memory.MemoryError):
            out["dropped"] += 1
            continue
        used.update(ids)
        out["merge"].append({"ids": ids, "topic": topic, "fact": text})
    for r in data.get("rewrite", []):
        try:
            fid = _id(r["id"])
            old = by_id[fid]
            text = memory._check_fact(r["fact"])
            if _protected(old, now) or len(text) >= len(old["fact"]) or fid in used:
                raise ValueError
        except (KeyError, TypeError, ValueError, memory.MemoryError):
            out["dropped"] += 1
            continue
        used.add(fid)
        out["rewrite"].append({"id": fid, "fact": text})
    for a in data.get("archive", []):
        try:
            fid = _id(a["id"])
            if fid not in by_id or fid in used or _protected(by_id[fid], now):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            out["dropped"] += 1
            continue
        used.add(fid)
        out["archive"].append({"id": fid, "reason": str(a.get("reason") or "")[:200]})
    removed = sum(len(m["ids"]) - 1 for m in out["merge"]) + len(out["archive"])
    if facts and len(facts) - removed < len(facts) * MIN_KEEP_FRACTION:
        raise TidyError("the proposal would remove too many facts; nothing changed")
    return out


# ------------------------------------------------------------------ apply / undo
def _snap(f: dict) -> dict:
    return {"id": f["id"], "topic": f["topic"], "fact": f["fact"]}


def apply(conn: sqlite3.Connection, plan: dict) -> Optional[dict]:
    """Apply a validated plan in one transaction and log it. Returns the log row, or None when
    nothing changed. Old facts are archived, never deleted."""
    ensure_table(conn)
    if not (plan["merge"] or plan["rewrite"] or plan["archive"]):
        return None
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        changes: list = []
        added: list = []
        archived: list = []

        def replace(kind: str, olds: list, topic: str, text: str) -> None:
            rows = [memory.get_fact(conn, i) for i in olds]
            if any(r is None or r["archived"] for r in rows):
                return  # changed since the proposal was made: leave it
            existing = memory._find_active(conn, text)
            new_id = memory.add_fact(conn, topic, text, "tidy")
            if existing is None:
                added.append(new_id)
                conn.execute("UPDATE memory SET created_at=? WHERE id=?",
                             (min(r["created_at"] for r in rows), new_id))
            for r in rows:
                if r["id"] != new_id and memory.archive_fact(conn, r["id"]):
                    archived.append(r["id"])
            changes.append({"kind": kind, "old": [_snap(r) for r in rows],
                            "new": _snap(memory.get_fact(conn, new_id))})

        for m in plan["merge"]:
            replace("merge", m["ids"], m["topic"], m["fact"])
        for r in plan["rewrite"]:
            old = memory.get_fact(conn, r["id"])
            if old is not None:
                replace("rewrite", [r["id"]], old["topic"], r["fact"])
        for a in plan["archive"]:
            old = memory.get_fact(conn, a["id"])
            if old is not None and memory.archive_fact(conn, a["id"]):
                archived.append(a["id"])
                changes.append({"kind": "archive", "old": [_snap(old)], "new": None,
                                "reason": a.get("reason", "")})
        counts = {k: sum(1 for c in changes if c["kind"] == k) for k in ("merge", "rewrite", "archive")}
        row = None
        if changes:
            cur = conn.execute(
                "INSERT INTO memory_tidy (created_at, merged, rewritten, archived, changes_json,"
                " added_ids_json, archived_ids_json) VALUES (?,?,?,?,?,?,?)",
                (runs._now(), counts["merge"], counts["rewrite"], counts["archive"],
                 json.dumps(changes, ensure_ascii=False), json.dumps(added), json.dumps(archived)))
            row = get_log(conn, int(cur.lastrowid))
        if own:
            conn.execute("COMMIT")
    except BaseException:
        if own:
            conn.execute("ROLLBACK")
        raise
    return row


def _log(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["changes"] = json.loads(d.pop("changes_json"))
    d["added_ids"] = json.loads(d.pop("added_ids_json"))
    d["archived_ids"] = json.loads(d.pop("archived_ids_json"))
    return d


def get_log(conn: sqlite3.Connection, tidy_id: int) -> Optional[dict]:
    ensure_table(conn)
    r = conn.execute("SELECT * FROM memory_tidy WHERE id=?", (tidy_id,)).fetchone()
    return _log(r) if r is not None else None


def last_log(conn: sqlite3.Connection) -> Optional[dict]:
    """The most recent pass that is not undone."""
    ensure_table(conn)
    r = conn.execute("SELECT * FROM memory_tidy WHERE undone_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    return _log(r) if r is not None else None


def undo(conn: sqlite3.Connection, tidy_id: int) -> Optional[dict]:
    """Archive the facts the pass created and restore the ones it archived. None when the
    pass is missing or already undone."""
    ensure_table(conn)
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        log = get_log(conn, tidy_id)
        if log is None or log["undone_at"]:
            res = None
        else:
            gone = sum(memory.archive_fact(conn, i) for i in log["added_ids"])
            back = sum(memory.restore_fact(conn, i) for i in log["archived_ids"])
            conn.execute("UPDATE memory_tidy SET undone_at=? WHERE id=?", (runs._now(), tidy_id))
            res = {"restored": back, "archived": gone}
        if own:
            conn.execute("COMMIT")
    except BaseException:
        if own:
            conn.execute("ROLLBACK")
        raise
    return res


# ------------------------------------------------------------------ running Claude
def _result_text(path: Path) -> str:
    """The text of the last stream-json `result` event, if it is not an error."""
    text = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("type") == "result":
                    res = ev.get("result")
                    text = res if not ev.get("is_error") and isinstance(res, str) else ""
    except OSError:
        return ""
    return text


def agent_argv(claude_bin: str, model: str = "") -> list:
    """`claude -p` reading its prompt from stdin, every tool denied: the facts are in the
    prompt and the answer is text."""
    return [
        claude_bin, "-p", "--output-format", "stream-json", "--verbose",
        "--disallowedTools", " ".join(["Bash", "WebFetch", "WebSearch", "Glob", "Grep", "Task",
                                       "NotebookEdit", "Read", "Write", "Edit"]),
        *agent_guard.SETTING_FLAGS,
    ] + (["--model", model] if model else [])


def claude_runner(cfg, claude_bin: str, timeout_s: float,
                  should_stop: Callable[[], bool] = lambda: False,
                  name: str = "memory-tidy") -> Callable[[str], str]:
    """A runner `prompt -> answer text`, started like every headless Claude of the worker.
    Raises LimitHit on the usage limit and TidyError on any other failure. `name` keeps the
    scratch folder and logs of another small task (the answers-only step) apart."""

    def run(prompt: str) -> str:
        runs_dir = Path(cfg.runs.runs_dir)
        work = runs_dir / name
        work.mkdir(parents=True, exist_ok=True)
        stdout_path, stderr_path = runs_dir / f"{name}.jsonl", runs_dir / f"{name}.stderr"
        with open(stdout_path, "wb") as so, open(stderr_path, "wb") as se:
            try:
                proc = subprocess.Popen(
                    agent_argv(claude_bin, cfg.runs.model), cwd=work, stdin=subprocess.PIPE,
                    stdout=so, stderr=se, start_new_session=True,
                    env=agent_guard.agent_env(os.environ))
            except OSError as e:
                raise TidyError(f"could not start claude: {e}") from None
            try:
                try:
                    proc.stdin.write(prompt.encode("utf-8"))
                    proc.stdin.close()
                except OSError:
                    pass
                end = time.monotonic() + timeout_s
                while True:
                    if should_stop():
                        raise TidyError("worker stopping")
                    try:
                        code = proc.wait(timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() > end:
                            raise TidyError(f"claude took too long (over {timeout_s / 60:g} min)")
            except BaseException:
                procutil.kill_group(proc)
                raise
            procutil.sigkill_group(proc.pid)
        for text in (procutil.result_event_error(stdout_path), procutil.last_line(stderr_path)):
            when = usage_limit.detect(text, _now())
            if when is not None:
                raise LimitHit(when)
        answer = _result_text(stdout_path)
        if code != 0 or not answer:
            tail = procutil.last_line(stderr_path) or procutil.result_event_error(stdout_path)
            raise TidyError(f"claude exited {code}" + (f": {tail}" if tail else ""))
        return answer
    return run


# ------------------------------------------------------------------ one pass
def tidy_once(conn: sqlite3.Connection, template: str, runner: Callable[[str], str],
              now: Optional[datetime] = None) -> Optional[dict]:
    """One pass: ask, validate, apply. Returns the log row (None when nothing changed).
    Raises TidyError (nothing changed) or LimitHit (from the runner)."""
    facts = memory.list_facts(conn)
    if len(facts) < 2:
        return None
    plan = validate(extract_json(runner(build_prompt(template, facts, now))), facts, now)
    return apply(conn, plan)


class TidyJob:
    """The worker's side: `tick` runs a pass in the main loop's idle moments."""

    def __init__(self, cfg, *, runner_factory: Callable[[], Callable[[str], str]],
                 pool=None, say: Callable[[str], None] = lambda m: None):
        self.cfg = cfg
        self.runner_factory = runner_factory
        self.pool = pool
        self.say = say
        self._thread: Optional[threading.Thread] = None

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def join(self, timeout: float) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def start(self, conn: sqlite3.Connection, *, idle: bool) -> bool:
        """Run a pass in the background (own DB connection) when one is due and `idle`."""
        if self.busy() or not idle or due(conn) is None:
            return False

        def work() -> None:
            c = None
            try:
                c = runs.connect(self.cfg.runs.runs_db)
                self.tick(c, idle=True)
            except Exception as e:  # noqa: BLE001 - a thread must never die silently
                self.say(f"memory tidy error: {e}")
            finally:
                if c is not None:
                    c.close()

        self._thread = threading.Thread(target=work, daemon=True, name="memory-tidy")
        self._thread.start()
        return True

    def tick(self, conn: sqlite3.Connection, *, idle: bool,
             now: Optional[datetime] = None) -> Optional[str]:
        """"tidied", "nothing", "limit", "failed", or None (did not run). `idle`: the pool's
        fill said "idle" (no run going, none queued, no usage-limit wait, no manual session)."""
        if not idle or due(conn, now) is None:
            return None
        if conn.execute("SELECT 1 FROM runs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            return None
        prev_last = settings.get_value(conn, KEY_LAST)
        was_requested = requested(conn)
        settings.set_value(conn, KEY_LAST, (now or _now()).isoformat(timespec="seconds"))
        settings.set_value(conn, KEY_REQUEST, None)
        settings.set_value(conn, KEY_ERROR, None)
        try:
            row = tidy_once(conn, load_template(self.cfg), self.runner_factory(), now)
        except LimitHit as e:
            # not a failed attempt: try again once the limit resets
            settings.set_value(conn, KEY_LAST, prev_last)
            if was_requested:
                request(conn)
            hit = getattr(self.pool, "_hit_limit", None)
            if hit is not None:
                hit(e.when)
            return "limit"
        except TidyError as e:
            settings.set_value(conn, KEY_ERROR, str(e)[:300])
            self.say(f"memory tidy failed: {e}")
            return "failed"
        return "tidied" if row else "nothing"


def status(conn: sqlite3.Connection) -> dict:
    """What the Memory page shows."""
    last = last_log(conn)
    return {
        "pending": requested(conn),
        "error": settings.get_value(conn, KEY_ERROR),
        "last": None if last is None else {
            "id": last["id"], "created_at": last["created_at"], "merged": last["merged"],
            "rewritten": last["rewritten"], "archived": last["archived"]},
    }
