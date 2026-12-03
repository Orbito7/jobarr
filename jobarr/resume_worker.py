"""Resume drafts in the worker, outside the run pool: one background job at a time.

Each main-loop tick (before Pool.fill's gates) starts, when idle, the first of:
  1. a `checking` draft: the check gate, no model. Runs even during a usage-limit wait or a
     manual session, so a by-hand edit never hangs;
  2. a `drafting` draft: the Claude edit (respects the limit wait and manual sessions);
  3. a due backup push (resume_backup).
Stdlib only."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import (agent_guard, memory, procutil, profile, resume_backup, resume_gate, resume_import, resume_store, runs,
               settings, usage_limit)
from .locks import manual_session_active
from .resume_tex import fill, has_blocks, normalize, sha, splice, split

DRAFTS_DIR = Path("out") / "resume-drafts"

DRAFT_PROMPT = """You are editing the candidate's master resume bank. Work only in this folder.

1. Read request.md (what to change) and, if it exists, facts.md (confirmed facts to fold in).
2. Edit draft.tex in place. It is LaTeX. Keep its conventions:
   - every \\item under an entry sits below a role comment line like "% --- Testing (QA, SWE roles)"; add one for new bullets;
   - keep the "(always keep one)" context bullets;
   - use only commands already used in draft.tex (\\item, \\textbf, \\textit, \\href, \\resumeSubheading, \\vspace, \\section, itemize).
3. Never invent numbers, names or facts that are not in request.md, facts.md or draft.tex. If something needed is missing, leave it out and say so in summary.json.
4. A fact that isn't worth a resume line is skipped, not forced in.
5. Never edit the lines between "% jobhub:header:begin" and "% jobhub:header:end" or between the two footer markers; jobhub fills them.
6. Write summary.json: {"title": "<one line, under 80 characters, what changed>", "skipped": [{"fact_id": 12, "reason": "<one line>"}]}. The fact_id is the number from facts.md: "[m12]" is 12.
Do not create or edit any other file.
"""

NO_CHANGE = "Claude didn't change the resume."
STATUS_POLL_S = 3  # how often a running Claude draft checks it wasn't discarded or replaced


def build_draft_command(claude_bin: str, model: str) -> list:
    return resume_import.agent_argv(claude_bin, DRAFT_PROMPT, model)


def _fact_id(v) -> Optional[int]:
    """12, "12" or "m12" (as facts.md shows it) -> 12."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        m = re.fullmatch(r"\s*m?(\d+)\s*", v)
        return int(m.group(1)) if m else None
    return None


def _summary(folder: Path) -> dict:
    """summary.json, keeping only the fields Jobarr uses; anything odd is dropped."""
    try:
        data = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict = {}
    title = data.get("title")
    if isinstance(title, str) and title.strip():
        out["title"] = title.strip()[:120]
    skipped = []
    for item in data.get("skipped") or [] if isinstance(data.get("skipped"), list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("reason"), str):
            continue
        fid = _fact_id(item.get("fact_id"))
        if fid is not None:
            skipped.append({"fact_id": fid, "reason": item["reason"].strip()[:200]})
    if skipped:
        out["skipped"] = skipped
    return out


def _exit_error(code: int, stdout_path: Path, stderr_path: Path) -> str:
    tail = procutil.last_line(stderr_path) or procutil.result_event_error(stdout_path)
    return f"claude exited {code}" + (f": {tail}" if tail else "")


def filled(conn, cfg, content: str, footer: Optional[bool] = None,
           details: Optional[dict] = None) -> str:
    """`content` with the header and footer blocks filled from the saved Profile. `footer=None`
    means the footer is on when a footer image is uploaded. Unchanged when there is no complete
    Profile or the text has no blocks (every version from before the migration).
    `details` (an import's proposed details) stand in for the Profile; a detail they lack keeps
    the template's own placeholder."""
    if not has_blocks(content):
        return content
    if details is not None:
        p = {"full_name": details.get("full_name") or "Your Name",
             "email": details.get("email") or "you@example.com",
             "phone": details.get("phone") or "", "links": details.get("links") or []}
    else:
        p = profile.get(conn)
        if not profile.is_complete(p):
            return content
    if footer is None:
        footer = profile.footer_path(cfg).is_file()
    return fill(content, profile.render_header(p), footer)


def footer_png(cfg) -> Optional[Path]:
    path = profile.footer_path(cfg)
    return path if path.is_file() else None


class ResumeJobs:
    def __init__(self, cfg, *, claude_bin: str, manual_lock: str, pool,
                 runner=resume_gate.default_runner, should_stop: Callable[[], bool] = lambda: False):
        self.cfg = cfg
        self.claude_bin = claude_bin
        self.manual_lock = manual_lock
        self.pool = pool
        self.runner = runner
        self.should_stop = should_stop
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------ scheduling
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def join(self, timeout: float) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _limit_waiting(self) -> bool:
        until = getattr(self.pool, "limit_until", None)
        return until is not None and datetime.now(timezone.utc) < until

    def _next(self, conn) -> Optional[tuple]:
        row = conn.execute("SELECT id FROM resume_drafts WHERE status='checking'"
                           " ORDER BY id LIMIT 1").fetchone()
        if row:
            return ("check", row["id"])
        if not self._limit_waiting() and not manual_session_active(self.manual_lock):
            now = datetime.now(timezone.utc)
            for r in conn.execute("SELECT id, retry_after FROM resume_drafts"
                                  " WHERE status='drafting' ORDER BY id"):
                try:
                    if r["retry_after"] and datetime.fromisoformat(r["retry_after"]) > now:
                        continue
                except ValueError:
                    pass
                return ("draft", r["id"])
        if settings.get_value(conn, profile.REFRESH_KEY) == "1" and resume_store.live_id(conn) is not None:
            return ("refresh", None)
        if resume_backup.due(self.cfg, conn, datetime.now(timezone.utc)):
            return ("backup", None)
        return None

    def tick(self, conn) -> Optional[str]:
        """Start the next job in the background when idle; returns its kind or None."""
        if self.busy() or self.should_stop():
            return None
        job = self._next(conn)
        if job is None:
            return None
        self._thread = threading.Thread(target=self._work, args=job, daemon=True,
                                        name=f"resume-{job[0]}")
        self._thread.start()
        return job[0]

    def _work(self, kind: str, did: Optional[int]) -> None:
        conn = None
        try:
            conn = runs.connect(self.cfg.runs.runs_db)
            if kind == "check":
                self._check(conn, did)
            elif kind == "draft":
                self._draft(conn, did)
            elif kind == "refresh":
                self._refresh(conn)
            else:
                resume_backup.run_backup(self.cfg, conn)
        except Exception as e:  # noqa: BLE001 - a job must never kill the worker
            print(f"worker resume {kind} {did} error: {e}", file=sys.stderr, flush=True)
            if conn is not None and did is not None:
                try:
                    status = "checking" if kind == "check" else "drafting"
                    resume_store.set_draft(conn, did, expect_status=status, status="failed",
                                           error=f"{'Check' if kind == 'check' else 'Draft'} crashed: {e}")
                except Exception:  # noqa: BLE001
                    pass
        finally:
            if conn is not None:
                conn.close()

    # ------------------------------------------------------------ jobs
    def _root(self) -> Path:
        return resume_store.resume_dir(self.cfg)

    def _refresh(self, conn) -> None:
        """Rebuild the live PDF from the saved Profile. The key is cleared first, so a Profile
        change during the build asks for another. A failed build keeps the old PDF."""
        settings.set_value(conn, profile.REFRESH_KEY, None)
        v = resume_store.live(conn)
        if v is None:
            return
        root = self._root()
        staging = root / "versions" / ".refresh"
        try:
            text = filled(conn, self.cfg, v["content"])
            res = resume_gate.run_gate(text, base_content=text, unlocked=True,
                                       footer_png=footer_png(self.cfg), out_dir=staging,
                                       runner=self.runner, repo_path=self.cfg.repo_path)
            if not res["ok"]:
                print(f"worker resume refresh: kept the old PDF ({'; '.join(res['problems'])})",
                      file=sys.stderr, flush=True)
                return
            dest = resume_store.artifact_dir(root, "versions", v["id"])
            if dest.exists():
                shutil.rmtree(dest)
            staging.rename(dest)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _check(self, conn, did: int) -> None:
        d = resume_store.get_draft(conn, did)
        base = resume_store.get_version(conn, d["base_version_id"]) if d else None
        if d is None or d["status"] != "checking":
            return
        if base is None:
            resume_store.set_draft(conn, did, expect_status="checking", status="failed",
                                   error="The version this draft was based on is gone.")
            return
        details = None
        if d["mode"] == "import" and d["details_json"]:
            try:
                details = json.loads(d["details_json"])
            except ValueError:
                details = None
            if not isinstance(details, dict):
                details = None
        res = resume_gate.run_gate(
            filled(conn, self.cfg, d["content"], details=details),
            base_content=filled(conn, self.cfg, base["content"], details=details),
            unlocked=bool(d["layout_unlocked"]), footer_png=footer_png(self.cfg),
            out_dir=resume_store.artifact_dir(self._root(), "drafts", did), runner=self.runner,
            repo_path=self.cfg.repo_path)
        resume_store.set_draft(conn, did, expect_status="checking",
                               status="ready" if res["ok"] else "failed",
                               check_json=json.dumps(res), checked_sha=sha(d["content"]))

    def _run_claude(self, conn, did: int, folder: Path, command: list):
        """Run `command` in `folder` for the `drafting` draft `did`, with the timeout, discard
        polling and usage-limit handling. Returns (exit code, stdout path, stderr path), or None
        when the draft was already dealt with (discarded, timed out, worker stopping, limit hit)."""
        runs_dir = Path(self.cfg.runs.runs_dir)
        runs_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = runs_dir / f"resume-draft-{did}.jsonl"
        stderr_path = runs_dir / f"resume-draft-{did}.stderr"
        timeout_s = self.cfg.runs.run_timeout_minutes * 60
        with open(stdout_path, "wb") as so, open(stderr_path, "wb") as se:
            proc = subprocess.Popen(command,
                                    cwd=folder, stdout=so, stderr=se, start_new_session=True,
                                    env=agent_guard.agent_env(os.environ))
            deadline = time.monotonic() + timeout_s
            next_poll = time.monotonic() + STATUS_POLL_S
            try:
                while True:
                    if time.monotonic() >= next_poll:
                        next_poll = time.monotonic() + STATUS_POLL_S
                        cur = resume_store.get_draft(conn, did)
                        if cur is None or cur["status"] != "drafting":
                            procutil.kill_group(proc)
                            return  # discarded or replaced: stop spending Claude on it
                    if self.should_stop():
                        procutil.kill_group(proc)
                        return  # stays drafting; the next worker start picks it up again
                    if time.monotonic() > deadline:
                        procutil.kill_group(proc)
                        resume_store.set_draft(
                            conn, did, expect_status="drafting", status="failed",
                            error=f"Claude took too long (over {timeout_s / 60:g} min).")
                        return
                    try:
                        code = proc.wait(timeout=min(1, STATUS_POLL_S))
                        break
                    except subprocess.TimeoutExpired:
                        continue
            except BaseException:
                procutil.kill_group(proc)
                raise
            procutil.sigkill_group(proc.pid)

        for text in (procutil.result_event_error(stdout_path), procutil.last_line(stderr_path)):
            when = usage_limit.detect(text, datetime.now(timezone.utc))
            if when is not None:
                hit = getattr(self.pool, "_hit_limit", None)
                if hit is not None:
                    hit(when)
                resume_store.set_draft(
                    conn, did, expect_status="drafting", error=None,
                    retry_after=when.astimezone(timezone.utc).isoformat(timespec="seconds"))
                return
        return code, stdout_path, stderr_path

    def _draft(self, conn, did: int) -> None:
        d = resume_store.get_draft(conn, did)
        if d is None or d["status"] != "drafting":
            return
        base = resume_store.get_version(conn, d["base_version_id"])
        if base is None:
            resume_store.set_draft(conn, did, expect_status="drafting", status="failed",
                                   error="The version this draft was based on is gone.")
            return
        if d["mode"] == "import":
            self._import(conn, d, base)
            return
        unlocked = bool(d["layout_unlocked"])
        base_text = filled(conn, self.cfg, base["content"])
        original = base_text if unlocked else split(base_text)[1]

        folder = Path(self.cfg.repo_path) / DRAFTS_DIR / str(did)
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        (folder / "draft.tex").write_text(original, encoding="utf-8")
        (folder / "request.md").write_text(d["request"] or "", encoding="utf-8")
        fact_ids = json.loads(d["fact_ids_json"] or "[]")
        if fact_ids:
            lines = []
            for fid in fact_ids:
                f = memory.get_fact(conn, int(fid))
                if f is not None:
                    lines.append(f"- [m{f['id']}] {f['fact']}")
            (folder / "facts.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

        res = self._run_claude(conn, did, folder, build_draft_command(self.claude_bin, self.cfg.runs.model))
        if res is None:
            return
        code, stdout_path, stderr_path = res

        summary = json.dumps(_summary(folder))
        if code != 0:
            resume_store.set_draft(conn, did, expect_status="drafting", status="failed",
                                   error=_exit_error(code, stdout_path, stderr_path), summary_json=summary)
            return
        try:
            draft = normalize((folder / "draft.tex").read_text(encoding="utf-8"))
        except OSError:
            draft = None
        if draft is None or draft == normalize(original):
            resume_store.set_draft(conn, did, expect_status="drafting", status="failed",
                                   error=NO_CHANGE, summary_json=summary)
            return
        content = draft if unlocked else splice(base_text, draft)
        resume_store.set_draft(conn, did, expect_status="drafting", status="checking",
                               content=content, summary_json=summary, error=None, retry_after=None)

    # ------------------------------------------------------------ import
    def _fail(self, conn, did: int, error: str, **fields) -> None:
        resume_store.set_draft(conn, did, expect_status="drafting", status="failed", error=error, **fields)

    def _import_text(self, conn, did: int) -> Optional[str]:
        """The cleaned text of the import's source, extracted from source.pdf when that is all
        there is. None after failing the draft."""
        src = resume_import.source_dir(self.cfg, did)
        txt, pdf = src / "source.txt", src / "source.pdf"
        if txt.is_file():
            text, from_pdf = txt.read_text(encoding="utf-8"), False
        elif pdf.is_file():
            try:
                res = self.runner(["pdftotext", "-layout", str(pdf), "-"], timeout=60)
            except FileNotFoundError:
                self._fail(conn, did, "pdftotext isn't installed on the worker.")
                return None
            except subprocess.TimeoutExpired:
                self._fail(conn, did, resume_import.NO_TEXT)
                return None
            if res.returncode != 0:
                self._fail(conn, did, resume_import.NO_TEXT)
                return None
            text, from_pdf = resume_import.clean_text(res.stdout or ""), True
        else:
            self._fail(conn, did, "The resume to import is missing. Upload it again.")
            return None
        if from_pdf and len("".join(text.split())) < 200:
            self._fail(conn, did, resume_import.NO_TEXT)
            return None
        if len(text) > resume_import.MAX_TEXT_CHARS:
            self._fail(conn, did, resume_import.TOO_LONG)
            return None
        if from_pdf:
            txt.write_text(text, encoding="utf-8")
        return text

    def _import(self, conn, d: dict, base: dict) -> None:
        did = d["id"]
        text = self._import_text(conn, did)
        if text is None:
            return
        original = split(base["content"])[1]
        folder = Path(self.cfg.repo_path) / DRAFTS_DIR / str(did)
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        (folder / "draft.tex").write_text(original, encoding="utf-8")
        (folder / "source.txt").write_text(text, encoding="utf-8")

        res = self._run_claude(conn, did, folder,
                               resume_import.build_import_command(self.claude_bin, self.cfg.runs.model))
        if res is None:
            return
        code, stdout_path, stderr_path = res
        summary = resume_import.read_summary(folder)
        stored = json.dumps({k: summary[k] for k in ("title", "skipped") if summary[k]})
        if code != 0:
            self._fail(conn, did, _exit_error(code, stdout_path, stderr_path), summary_json=stored)
            return
        try:
            draft = normalize((folder / "draft.tex").read_text(encoding="utf-8"))
        except OSError:
            draft = None
        if draft is None or draft == normalize(original):
            self._fail(conn, did, NO_CHANGE, summary_json=stored)
            return
        if any(m in draft for m in resume_import.TEMPLATE_MARKERS):
            self._fail(conn, did, resume_import.EXAMPLE_LEFT, summary_json=stored)
            return
        resume_store.set_draft(
            conn, did, expect_status="drafting", status="checking",
            content=splice(base["content"], draft), summary_json=stored, error=None,
            retry_after=None,
            details_json=json.dumps(resume_import.usable_details(summary["details"]),
                                    ensure_ascii=False))
