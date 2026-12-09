"""Headless apply worker: claims queued runs from jobhub.db, up to "Tailor at once" (Settings)
at a time, each in its own thread with its own DB connection. Each run is `claude -p` as a
subprocess; the worker validates result.json and records the tracker row (applications table).
Runs in its own container. Stdlib + Jobarr's stdlib-only modules only."""

from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from . import agent_guard, answer_tasks, applications, checks, env, form_questions, freetext, memory, memory_routing, memory_tidy, plugin_api, plugins, posting_links, procutil, profile, resume_store, resume_tex, resume_worker, runfiles, runs, settings, setup_state, usage_limit
from .config import load_config
from .locks import manual_session_active
from .results import ResultError, read_result, validate_result
from .names import file_stem
from .notify import notify_user

KILL_GRACE_S = 10
HEARTBEAT_S = 30  # refresh worker_state this often during a run
STOP_POLL_S = 1  # a running run notices SIGTERM within this
PAUSED_SLEEP_S = 10
IDLE_SLEEP_S = 5
BUSY_SLEEP_S = 2  # loop pace while runs are going
DEFAULT_MANUAL_LOCK = "/tmp/claude-manual.lock"

# Claude Code splits these lists on spaces only outside parentheses. No cp:
# the Edit deny on ./resume/** also blocks a cp that reads from resume/, so the
# worker stages footer.png itself and the letter .tex is written with Write.
# No pdftotext: `pdftotext <pdf> <file>` writes to any path, past the Edit rules below.
# No tectonic: its options write and fetch anywhere (--outdir, --makefile-rules,
# --web-bundle, -Z). Runs compile with jobHunt's scripts/compile_tex.py (fixed flags).
# Reads outside the repo are denied by agent_guard (see disallowed_tools).
ALLOWED_TOOLS = (
    "Read Write Edit Glob Grep Bash(python3 scripts/compile_tex.py:*) Bash(pdfinfo:*) "
    "Bash(mkdir:*) Bash(ls:*) Bash(python3 scripts/check.py:*)"
)
LOGIN_CHECK_S = 60.0  # how often the worker reports whether Claude is signed in
REVIEW_FAILED = "Instructions check failed: {}"
PROFILE_MISSING = "Fill in your details on the Profile page first."
MASTER_UNMARKED = "Run the one-time resume update first (see Resume header and footer markers in deploy/DEPLOY.md)."
FOOTER_REQUIRED = "Upload the footer image on the Profile page first."
# The JD is untrusted text, so the anti-goals are enforced here and not only
# in the prompt. Paths are relative to the worker's cwd (the workflow
# folder). Edit(...) path rules also cover the Write tool and Bash redirect
# targets; the Write(...) twins are kept as belt and braces. acceptEdits
# auto-approves rm/rmdir/mv/sed/touch inside the repo regardless of
# --allowedTools, so those are denied outright (the commands never need them).
# A run only ever writes inside its own out folder. Everything it could turn into code
# the worker runs (scripts/), instructions later runs load (AGENTS.md, CLAUDE.md,
# prompts/, .claude/), or other jobs' inputs (jobs/) is read-only to it.
_PROTECTED = ("./resume/**", "./prompts/**", "./.claude/**",
              "./scripts/**", "./tests/**", "./docs/**", "./jobs/**", "./.git/**",
              "./AGENTS.md", "./CLAUDE.md", "./README.md", "./.gitignore",
              "./out/**/master.tex", "./out/**/profile.json", "./out/**/letter-template.tex",
              "./out/**/footer.png", "./out/**/source-notes.md", "./out/**/form-questions.json")


def disallowed_tools() -> str:
    """The --disallowedTools value: the protected paths above plus the footer image under
    each name the loaded plug-ins list (plugins.footer_aliases)."""
    paths = _PROTECTED + tuple(f"./out/**/{name}" for name in plugins.footer_aliases())
    return " ".join(
        ["WebFetch", "WebSearch"]
        + [f"{tool}({path})" for path in paths for tool in ("Edit", "Write")]
        + [f"Bash({cmd}:*)" for cmd in ("rm", "rmdir", "mv", "sed", "touch")]
        + list(agent_guard.TAILOR_READ_DENY)
    )

_stop = False


class WorkerStopping(BaseException):
    """SIGTERM arrived during a run. A BaseException so the run's cleanup
    (kill the process group, restore PDFs) runs but nothing swallows it."""


class RunCanceled(BaseException):
    """The user asked to stop this run while it runs. A BaseException for the same reason as
    WorkerStopping: the run's cleanup (kill the group, restore PDFs) runs, nothing swallows it."""


CANCELED_ERROR = "Canceled while running"


def _loaded(run: dict):
    """The loaded adapter for the run's source, or None (a feed or pasted job)."""
    source = run.get("job_ats")
    return plugins.current().get(source) if source else None


def _extension_source(run: dict) -> bool:
    """Whether the run's job came from a plug-in that takes jobs from the extension."""
    loaded = _loaded(run)
    return loaded is not None and plugins.is_extension(loaded)


def _clean_title(run: dict, title: str) -> str:
    """The title with the source's own noise stripped (the adapter's clean_title), or as is."""
    loaded = _loaded(run)
    cleaned = plugins.call(loaded, "clean_title", title, default=None) if loaded else None
    return cleaned if isinstance(cleaned, str) else title


def _stored_job(cfg, run: dict):
    """The run's job as its adapter reads it (plugin_api.get_job), or None."""
    if _loaded(run) is None or not run.get("job_id"):
        return None
    return plugin_api.get_job(cfg, run["job_ats"], run["job_id"])


def _job_for_adapter(cfg, run: dict) -> dict:
    """The stored job, or what the run knows when the row is gone: the adapter's rules still
    apply, so it gets a job either way."""
    job = _stored_job(cfg, run)
    if job is None:
        job = {"ats": run.get("job_ats"), "job_id": run.get("job_id"),
               "company": run.get("job_company"), "company_name": run.get("company"),
               "title": run.get("title"), "extra": {}, "raw": {}}
    return job


def _source_notes(cfg, run: dict) -> Optional[str]:
    """The adapter's prompt notes for this run's job (source-notes.md), or None. An adapter
    whose prompt_notes raises fails the run: its rules must not be dropped silently."""
    loaded = _loaded(run)
    if loaded is None or not callable(getattr(loaded.plugin, "prompt_notes", None)):
        return None
    notes = plugins.call(loaded, "prompt_notes", _job_for_adapter(cfg, run))
    return notes if isinstance(notes, str) else None


def _source_warnings(cfg, run: dict) -> list:
    """The adapter's review warnings for this run's job, or []. A hook that raises gives one
    warning instead: a person must look, and the finished run is not lost."""
    loaded = _loaded(run)
    if loaded is None or not callable(getattr(loaded.plugin, "review_warnings", None)):
        return []
    try:
        found = plugins.call(loaded, "review_warnings", _job_for_adapter(cfg, run))
    except Exception as e:  # noqa: BLE001 - an adapter bug must not lose a finished run
        print(f"worker review: {e}", file=sys.stderr, flush=True)
        return [REVIEW_FAILED.format(str(e)[:200])]
    if not isinstance(found, (list, tuple)):
        return []
    return [w.strip() for w in found if isinstance(w, str) and w.strip()]


def agent_argv(claude_bin: str, prompt: str, model: str = "") -> list:
    """Every flag a tailoring run starts `claude` with."""
    return [
        claude_bin, "-p", prompt,
        "--output-format", "stream-json", "--verbose",
        "--permission-mode", "acceptEdits",
        "--allowedTools", ALLOWED_TOOLS,
        "--disallowedTools", disallowed_tools(),
        *agent_guard.SETTING_FLAGS,
    ] + (["--model", model] if model else [])


def build_command(run: dict, claude_bin: str, model: str = "") -> list:
    if run["kind"] == "revise":
        prompt = f"/apply-revise {run['out_folder']}"
    else:
        prompt = f"/apply-auto {run['inbox_relpath']} {run['out_folder']}"
        name = file_stem(run.get("company") or "", _clean_title(run, run.get("title") or ""))
        if name:
            prompt += f" name={name}"
        if run.get("force"):
            prompt += " force"
    return agent_argv(claude_bin, prompt, model)


_last_line = procutil.last_line
_result_event_error = procutil.result_event_error


def _current_result_done(out_dir: Path) -> bool:
    try:
        data = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("status") == "done"


def _backup_pdfs(out_dir: Path) -> list:
    """Copy each PDF in out_dir to <name>.prev.pdf (and report.md to
    report.prev.md) before a revise run and return the (file, backup) pairs. Done here, not by claude, so the headless
    run needs no general cp permission. If the folder's current result is not
    `done` (an earlier revise died), the PDFs may be broken, so an existing
    backup is kept instead of overwritten."""
    keep_existing = not _current_result_done(out_dir)
    pairs = []
    for pdf in sorted(out_dir.glob("*.pdf")):
        if pdf.name.endswith(".prev.pdf"):
            continue
        prev = pdf.with_name(pdf.name[: -len(".pdf")] + ".prev.pdf")
        if not (keep_existing and prev.exists()):
            shutil.copyfile(pdf, prev)
        pairs.append((pdf, prev))
    report = out_dir / "report.md"
    if report.is_file():
        prev = out_dir / "report.prev.md"
        if not (keep_existing and prev.exists()):
            shutil.copyfile(report, prev)
        pairs.append((report, prev))
    else:
        # no report before the run: one the run writes is removed if it doesn't end done
        pairs.append((report, None))
    return pairs


def _restore_pdfs(pairs: list) -> None:
    for pdf, prev in pairs:
        try:
            if prev is None:
                pdf.unlink(missing_ok=True)
                continue
            shutil.copyfile(prev, pdf)
        except OSError as e:
            print(f"worker: could not restore {pdf}: {e}", file=sys.stderr, flush=True)


_sigkill_group = procutil.sigkill_group


def _kill_group(proc: subprocess.Popen) -> None:
    procutil.kill_group(proc, KILL_GRACE_S)  # read at call time (tests shorten it)


def _result_sig(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _wait_with_heartbeat(proc: subprocess.Popen, timeout_s: float, heartbeat,
                         cancel_requested=None) -> int:
    """Wait for proc, checking for a stop request every STOP_POLL_S (raising WorkerStopping in
    this run's thread: SIGTERM itself only sets _stop, so it never lands in the middle of a DB
    or tracker write) and calling heartbeat() every HEARTBEAT_S so the Runs page doesn't show a
    long run as "Worker offline". `cancel_requested()` (a cheap DB read) is checked every poll and
    raises RunCanceled. Raises subprocess.TimeoutExpired at the deadline."""
    deadline = time.monotonic() + timeout_s
    next_beat = time.monotonic() + HEARTBEAT_S
    while True:
        if _stop:
            raise WorkerStopping()
        if cancel_requested is not None:
            try:
                asked = cancel_requested()
            except Exception as e:  # noqa: BLE001 - a busy DB must not abort the run
                asked = False
                print(f"worker cancel check error: {e}", file=sys.stderr, flush=True)
            if asked:
                raise RunCanceled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout_s)
        try:
            return proc.wait(timeout=min(STOP_POLL_S, HEARTBEAT_S, remaining))
        except subprocess.TimeoutExpired:
            if heartbeat is not None and time.monotonic() >= next_beat:
                next_beat = time.monotonic() + HEARTBEAT_S
                try:
                    heartbeat()
                except Exception as e:  # noqa: BLE001 - never abort a run over this
                    print(f"worker heartbeat error: {e}", file=sys.stderr, flush=True)


def _execute(cfg, run: dict, claude_bin: str, timeout_s: float, heartbeat=None,
             memory_md: str = "", master_tex: Optional[str] = None,
             prof: Optional[dict] = None, footer: bool = True,
             cancel_requested=None) -> tuple:
    """Return (status, fit, error). A revise that does not end `done` gets the
    previous PDFs back, so a half-finished recompile never replaces them."""
    out_dir = Path(cfg.repo_path) / run["out_folder"]
    backups = _backup_pdfs(out_dir) if run["kind"] == "revise" and out_dir.is_dir() else []
    status = "failed"
    try:
        status, fit, error = _run_claude(cfg, run, claude_bin, timeout_s, heartbeat, memory_md,
                                         master_tex, prof, footer, cancel_requested)
        return status, fit, error
    finally:
        if status != "done":
            _restore_pdfs(backups)
            if backups:
                _resync_report(cfg, run, out_dir)


def _run_claude(cfg, run: dict, claude_bin: str, timeout_s: float, heartbeat,
                memory_md: str = "", master_tex: Optional[str] = None,
                prof: Optional[dict] = None, footer: bool = True,
                cancel_requested=None) -> tuple:
    repo = Path(cfg.repo_path)
    out_dir = repo / run["out_folder"]
    runs_dir = Path(cfg.runs.runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    # The run's read-only files: profile.json, the filled letter template, a snapshot of
    # Jobarr's live master resume (revise runs too), the footer image when it is on, and the
    # job's adapter's prompt notes (source-notes.md) when it has them.
    notes = _source_notes(cfg, run)
    runfiles.stage(cfg, out_dir, p=prof, footer=footer, master_tex=master_tex, notes=notes)
    if run["kind"] == "revise":
        answers = json.loads(run.get("answers_json") or "[]")
        (out_dir / "answers.json").write_text(
            json.dumps(answers, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        # The user's change request, when there is one; a stale copy from an
        # earlier revise run must never reach this run.
        change_path = out_dir / "change-request.md"
        change = run.get("change_request")
        if change:
            change_path.write_text(change + "\n", encoding="utf-8")
        else:
            change_path.unlink(missing_ok=True)
    staged = _stage_form_questions(cfg, run, out_dir)
    if callable(memory_md):
        memory_md = memory_md(cfg, run, out_dir, staged)
    # Always rewritten, so a run never sees an older copy of memory.
    (out_dir / "memory.md").write_text(memory_md or memory.render_markdown([], date.today().isoformat()),
                                       encoding="utf-8")
    result_path = out_dir / "result.json"
    before = None
    if run["kind"] == "revise":
        # /apply-revise reads the previous result.json, so keep it and detect
        # a run that left it untouched instead.
        before = _result_sig(result_path)
    else:
        try:
            result_path.unlink()
        except FileNotFoundError:
            pass

    stdout_path = runs_dir / f"{run['id']}.jsonl"
    stderr_path = runs_dir / f"{run['id']}.stderr"
    with open(stdout_path, "wb") as so, open(stderr_path, "wb") as se:
        proc = subprocess.Popen(
            build_command(run, claude_bin, cfg.runs.model), cwd=cfg.repo_path,
            stdout=so, stderr=se, start_new_session=True, env=agent_guard.agent_env(os.environ),
        )
        try:
            code = _wait_with_heartbeat(proc, timeout_s, heartbeat, cancel_requested)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            return "failed", None, f"timed out after {timeout_s / 60:g} min"
        except BaseException:
            _kill_group(proc)
            raise
        _sigkill_group(proc.pid)  # clean up leftover background children

    try:
        if before is not None and _result_sig(result_path) == before:
            raise ResultError("no result.json written")
        result = read_result(cfg.repo_path, run["out_folder"], kind=run["kind"])
    except ResultError as e:
        # the Claude usage limit: requeued, not failed (the reset time travels as the error)
        for text in (_result_event_error(stdout_path), _last_line(stderr_path)):
            when = usage_limit.detect(text, datetime.now(timezone.utc))
            if when is not None:
                return "limit", None, when.isoformat(timespec="seconds")
        if code != 0:
            err = f"claude exited {code}"
            tail = _last_line(stderr_path) or _result_event_error(stdout_path)
            return "failed", None, f"{err}: {tail}" if tail else err
        return "failed", None, str(e)

    _save_copy(cfg, run, out_dir, result, runs_dir / f"{run['id']}.result.json", master_tex,
               prof, footer, notes)
    status, fit, error = result["status"], result.get("fit"), None
    if status == "done":
        _save_form_answers(cfg, run, out_dir, staged)
    if status == "failed":
        error = result["error"]
    elif status == "done" and run["kind"] == "apply":
        try:
            _record_prepared(cfg, run, result.get("tracker_row") or {})
        except Exception as e:  # noqa: BLE001 - the run itself succeeded
            error = f"tracker row not saved: {e}"
    return status, fit, error


def _stage_form_questions(cfg, run: dict, out_dir: Path) -> list:
    """Write form-questions.json (the job's free-text application questions) into the out
    folder for the run to answer, and return them. An apply run fetches them from the job's
    board (best effort: [] on any problem); a revise run starts from the previous run's
    answers, edits included. Never raises."""
    items: list = []
    try:
        (out_dir / freetext.ANSWERS_FILE).unlink(missing_ok=True)
        if run["kind"] == "revise":
            conn = runs.connect(cfg.runs.runs_db)
            try:
                items = freetext.previous(conn, cfg.runs.runs_dir, run["out_folder"], run["id"]) or []
            finally:
                conn.close()
        elif run.get("job_ats") and run.get("job_company") and run.get("job_id"):
            conn = runs.connect(cfg.runs.runs_db)
            try:
                start = ((profile.get(conn) or {}).get("start_date") or "").strip()
            finally:
                conn.close()
            items = [{"question": q["question"], "answer": "", "needs_user": False, "edited": False}
                     for q in form_questions.fetch(run["job_ats"], run["job_company"], run["job_id"],
                                                   availability=bool(start))]
        target = out_dir / freetext.QUESTIONS_FILE
        if items:
            target.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        else:
            target.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001 - answers are a bonus, never fail the run
        freetext.say(f"could not stage questions: {e}")
        return []
    return items


def _save_form_answers(cfg, run: dict, out_dir: Path, staged: list) -> None:
    """After a done run: save its form-answers.json (lined up with the staged questions) as the
    run's application answers. A revise that wrote none keeps the previous answers. Never raises."""
    if not staged:
        return
    try:
        try:
            written = json.loads((out_dir / freetext.ANSWERS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            written = staged if run["kind"] == "revise" else None
        freetext.save(cfg.runs.runs_dir, run["id"], freetext.merge(staged, written))
    except Exception as e:  # noqa: BLE001
        freetext.say(f"could not save answers: {e}")


def _resync_report(cfg, run: dict, out_dir: Path) -> None:
    """After a failed revise is rolled back, Jobarr's saved copy must show the report that is
    on disk again (or the one inside an old-style result.json), not the rejected new one.
    Never raises."""
    dest = Path(cfg.runs.runs_dir) / f"{run['id']}.result.json"
    try:
        saved = json.loads(dest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return  # no saved copy: nothing shows the report
    try:
        saved["report_md"] = (out_dir / "report.md").read_text(encoding="utf-8")
    except OSError:
        try:
            own = json.loads((out_dir / "result.json").read_text(encoding="utf-8")).get("report_md")
        except (OSError, ValueError, AttributeError):
            own = None
        if isinstance(own, str):
            saved["report_md"] = own
        else:
            saved.pop("report_md", None)
    try:
        dest.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as e:
        print(f"worker: could not update {dest}: {e}", file=sys.stderr, flush=True)


def _save_copy(cfg, run, out_dir: Path, result: dict, dest: Path,
               master_tex: Optional[str] = None, prof: Optional[dict] = None,
               footer: bool = True, notes: Optional[str] = None) -> None:
    """Jobarr's copy of the result: report.md folded in as report_md (old results carry it
    inside already), plus the post-run check's warnings for a done run."""
    saved = dict(result)
    saved["footer"] = bool(footer)
    try:
        saved["report_md"] = (out_dir / "report.md").read_text(encoding="utf-8")
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f"worker: could not read report.md: {e}", file=sys.stderr, flush=True)
    if saved.get("status") == "done":
        # a run that edited its snapshot or profile.json can't fool the check
        runfiles.stage(cfg, out_dir, p=prof, footer=footer, master_tex=master_tex, notes=notes)
        saved["warnings"] = _source_warnings(cfg, run) + checks.run_check(
            cfg.repo_path, run["out_folder"],
            expect=[saved.get("resume_pdf"), saved.get("cover_pdf")])
    dest.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _record_prepared(cfg, run, row: dict) -> None:
    """The tracker row for a finished tailoring run, keyed by the run's job when it has one."""
    posting = str(row.get("posting_id_or_url") or "").strip()
    if run["job_ats"]:
        key = applications.job_key(run["job_ats"], run["job_company"], run["job_id"])
    else:
        key = posting if posting.startswith("http") else None
    conn = runs.connect(cfg.runs.runs_db)
    try:
        link = posting_links.http_url(posting)
        # the worker has no jobwatch: only the intake header can fill the link, and a job whose
        # source is a loaded adapter gets none (posting_links.run_urls has the same rule)
        if link is None and run["inbox_relpath"] and not _extension_source(run):
            try:
                link = posting_links.header_url(str(Path(cfg.repo_path) / run["inbox_relpath"]))
            except Exception:  # noqa: BLE001 - never block the tracker row
                link = None
        _prepared(conn, run, row, key, posting, link)
    finally:
        conn.close()


def _prepared(conn, run, row: dict, key, posting: str, link: Optional[str] = None) -> None:
    applications.record_prepared(
        conn, posting_key=key, company=str(row.get("company") or run["company"] or ""),
        role=str(row.get("role") or run["title"] or ""), source=str(row.get("source") or ""),
        posting_url=link,
        fit_notes=str(row.get("notes") or ""), run_id=run["id"])


JD_CHARS = 60000  # most of the job text read for memory routing


def _job_text(cfg, run: dict, out_dir: Path) -> str:
    """The posting text for memory routing: the saved jd.txt (a revise), else the inbox file."""
    parts = [run.get("company") or "", run.get("title") or ""]
    for path in (out_dir / "jd.txt", Path(cfg.repo_path) / (run.get("inbox_relpath") or "")):
        try:
            if path.is_file():
                parts.append(path.read_text(encoding="utf-8", errors="replace")[:JD_CHARS])
                break
        except OSError:
            continue
    return "\n".join(parts)


def _memory_md(conn):
    """A callable the run calls once its form questions are staged: it gives memory.md with only
    the facts relevant to this run (see memory_routing)."""
    def build(cfg, run: dict, out_dir: Path, staged: list) -> str:
        today = date.today().isoformat()
        try:
            return memory_routing.render(
                memory.list_facts(conn), today, jd_text=_job_text(cfg, run, out_dir),
                questions=[q.get("question") for q in staged if isinstance(q, dict)],
                change_request=(run.get("change_request") or "") if run["kind"] == "revise" else "")
        except Exception:  # noqa: BLE001 - a memory problem must never block a run
            return memory.render_markdown([], today)
    return build


def _apply_memory_updates(cfg, conn, run: dict) -> None:
    """After a done revise: fold its memory_updates into memory. Never raises."""
    runs_dir = Path(cfg.runs.runs_dir)
    try:
        data = json.loads((runs_dir / f"{run['id']}.result.json").read_text(encoding="utf-8"))
        result = validate_result(data, kind="revise", out_folder=run["out_folder"])
        res = memory.apply_updates(conn, result["memory_updates"], run["id"])
        if res["rejected"]:
            with open(runs_dir / f"{run['id']}.stderr", "a", encoding="utf-8") as f:
                f.write(f"memory: {res['rejected']} updates rejected\n")
    except Exception as e:  # noqa: BLE001
        print(f"worker memory update error: {e}", file=sys.stderr, flush=True)


LIMIT_ERROR = "Claude usage limit reached; tried 3 times"
MASTER_MISSING = "No master resume in Jobarr"
LOST_ERROR = "worker could not save this run's result"
FINISH_TRIES = 3
FINISH_RETRY_S = 2  # between tries; each try already waits out a locked DB (30 s)


def _final_write(run_id: int, write):
    """A run's last DB write (finish, or requeue for the usage limit), tried FINISH_TRIES
    times. The last error is raised: the run's thread ends and Pool.fill fails the row,
    so it never stays `running`."""
    for attempt in range(1, FINISH_TRIES + 1):
        try:
            return write()
        except sqlite3.Error as e:
            if attempt == FINISH_TRIES:
                raise
            print(f"worker run {run_id}: final write failed ({e}); trying again",
                  file=sys.stderr, flush=True)
            time.sleep(FINISH_RETRY_S)


def process_run(cfg, conn, run: dict, *, claude_bin: str, timeout_s: float,
                heartbeat=None, on_limit=None) -> str:
    """Process an already-claimed run. Always ends by calling finish_run, or, when it hit the
    Claude usage limit, by putting it back in the queue (the third hit in a row fails it) and
    calling on_limit(reset: datetime). `heartbeat`: called during a long run (default: mark this
    run as the worker's one running run)."""
    if heartbeat is None:
        heartbeat = lambda: runs.set_worker_state(conn, "running", run["id"])  # noqa: E731
    claude_ran = False
    try:
        master = resume_store.live(conn)
        prof = profile.get(conn)  # read once, when the run is claimed
        if not profile.is_complete(prof):
            status, fit, error = "failed", None, PROFILE_MISSING
        elif master is None:
            status, fit, error = "failed", None, MASTER_MISSING
        elif resume_store.is_template(master):
            # queued before an Undo back to the starting template: never tailor its examples
            status, fit, error = "failed", None, setup_state.RESUME_FIRST
        else:
            # NULL (a run from before the choice) had the footer; no image, no footer
            wanted = run.get("footer")
            # a source whose adapter requires the footer (same test as run_queue.footer_for)
            required = plugins.requires_footer(run.get("job_ats"))
            wants_footer = required or wanted is None or bool(wanted)
            has_image = profile.footer_path(cfg).is_file()
            footer = wants_footer and has_image
            if not footer and not resume_tex.has_blocks(master["content"]):
                status, fit, error = "failed", None, MASTER_UNMARKED
            elif wants_footer and not has_image and required:
                # the source requires the footer; other runs fall back to none
                status, fit, error = "failed", None, FOOTER_REQUIRED
            else:
                runs.set_master_version(conn, run["id"], master["id"])
                status, fit, error = _execute(
                    cfg, run, claude_bin, timeout_s, heartbeat=heartbeat, memory_md=_memory_md(conn),
                    master_tex=master["content"], prof=prof, footer=footer,
                    cancel_requested=lambda: runs.cancel_requested(conn, run["id"]),
                )
                claude_ran = True
    except RunCanceled:
        status, fit, error = "canceled", None, CANCELED_ERROR
    except WorkerStopping:
        status, fit, error = "failed", None, "worker stopped during run"
    except Exception as e:  # noqa: BLE001 - any failure must finish the run
        status, fit, error = "failed", None, f"worker error: {e}"
    if status == "limit":
        try:
            when = datetime.fromisoformat(error)
        except (TypeError, ValueError):
            when = datetime.now(timezone.utc) + usage_limit.DEFAULT_WAIT
        if on_limit is not None:
            on_limit(when)
        if _final_write(run["id"], lambda: runs.requeue_for_limit(
                conn, run["id"], LIMIT_ERROR)) == "queued":
            return "limit"
        status, fit, error = "failed", None, LIMIT_ERROR
    else:
        if status == "failed" and _signed_out(error):
            _report_login(conn, "missing", stamp=True)
        elif claude_ran and status != "failed":
            _signed_in_again(conn)  # a run got through Claude: the login works
        _final_write(run["id"], lambda: runs.finish_run(
            conn, run["id"], status, fit=fit, error=error))
    if status == "done" and run["kind"] == "revise":
        _apply_memory_updates(cfg, conn, run)
    if status != "canceled":  # the user asked for it: no ping
        _ping(cfg, run, status)
    return status


def _ping(cfg, run: dict, status: str) -> None:
    """The private run-finished ping, for a job whose source is an extension plug-in: the
    adapter's label and the job's reference (its job id when the adapter gives none)."""
    loaded = _loaded(run)
    if loaded is None or not plugins.is_extension(loaded):
        return
    try:
        ref = plugins.describe(loaded, _stored_job(cfg, run))["ref"] or run["job_id"]
        who = f'{run["company"]}, {run["title"]} ({loaded.label} {ref})'
        notify_user(f"Jobarr: PDFs ready for {who}" if status == "done"
                    else f"Jobarr: {who} {status}")
    except Exception:  # noqa: BLE001 - a missed ping must never fail the run
        pass


def _signed_out(text: Optional[str]) -> bool:
    """Claude's sign-in error in a failed run's error. Only the CLI's own failure counts (the
    error starts "claude exited", which carries its stderr or result event), never text Claude
    wrote into result.json, which can quote a job description."""
    t = (text or "").lower()
    return t.startswith("claude exited") and ("invalid api key" in t or "please run /login" in t)


def _report_login(conn, state: str, *, stamp: bool = False) -> None:
    """Tell Jobarr whether Claude is signed in (the first-run setup reads it). With `stamp`,
    also remember the login file's mtime, so the periodic report only clears "missing" once
    that file changes. Never raises."""
    try:
        settings.set_value(conn, setup_state.CLAUDE_LOGIN, state)
        if stamp:
            settings.set_value(conn, setup_state.CLAUDE_LOGIN_STAMP,
                               setup_state.credentials_stamp(Path.home()))
    except Exception as e:  # noqa: BLE001 - reporting must never stop the worker
        print(f"worker login report error: {e}", file=sys.stderr, flush=True)


def _signed_in_again(conn) -> None:
    try:
        if settings.get_value(conn, setup_state.CLAUDE_LOGIN) == "missing":
            _report_login(conn, "ok")
    except Exception as e:  # noqa: BLE001
        print(f"worker login report error: {e}", file=sys.stderr, flush=True)


def _report_login_now(conn, *, first: bool = False) -> None:
    """The periodic report. A run that hit the sign-in error marked "missing"; that mark holds
    until the login file changes (or the worker restarts: `first`). Never raises."""
    try:
        state = setup_state.claude_login_state(Path.home(), os.environ)
        if (state == "ok" and not first
                and settings.get_value(conn, setup_state.CLAUDE_LOGIN) == "missing"):
            marked = settings.get_value(conn, setup_state.CLAUDE_LOGIN_STAMP)
            if marked is not None and marked == setup_state.credentials_stamp(Path.home()):
                return
        _report_login(conn, state)
    except Exception as e:  # noqa: BLE001 - reporting must never stop the worker
        print(f"worker login report error: {e}", file=sys.stderr, flush=True)


def _sleep(seconds: float) -> None:
    end = time.monotonic() + seconds
    while not _stop and time.monotonic() < end:
        time.sleep(min(0.5, max(0.0, end - time.monotonic())))


def run_once(cfg, conn, *, claude_bin: str, manual_lock: str, timeout_s: float) -> str:
    """One loop iteration: "paused" | "idle" | the final status of a run."""
    if manual_session_active(manual_lock):
        runs.set_worker_state(conn, "paused_manual")
        return "paused"
    run = runs.claim_next(conn)
    if run is None:
        runs.set_worker_state(conn, "idle")
        return "idle"
    runs.set_worker_state(conn, "running", run["id"])
    return process_run(cfg, conn, run, claude_bin=claude_bin, timeout_s=timeout_s)


class Pool:
    """Up to "Tailor at once" runs going at the same time, one thread each. Only the main
    thread claims runs and writes worker_state; each run thread has its own connection."""

    def __init__(self, cfg, *, claude_bin: str, manual_lock: str, timeout_s: float):
        self.cfg = cfg
        self.claude_bin = claude_bin
        self.manual_lock = manual_lock
        self.timeout_s = timeout_s
        self._threads: dict = {}  # run id -> Thread
        self._lock = threading.Lock()
        self.limit_until: Optional[datetime] = None  # no claims before this (usage limit)

    def active(self) -> list:
        with self._lock:
            for rid in [r for r, t in self._threads.items() if not t.is_alive()]:
                del self._threads[rid]
            return sorted(self._threads)

    def fill(self, conn) -> str:
        """Claim runs until the pool is full: "limit" (waiting for the Claude usage limit to
        reset), "paused" (manual session), "busy" (runs going) or "idle" (none). Neither
        "limit" nor "paused" stops runs already going."""
        # a run whose thread ended without its final write landing (see _final_write)
        lost = runs.fail_lost(conn, self.active(), LOST_ERROR)
        if lost:
            print(f"worker: failed {lost} run(s) left running with no thread",
                  file=sys.stderr, flush=True)
        until = self.limit_until
        if until is not None:
            if datetime.now(timezone.utc) < until:
                return "limit"
            self.limit_until = None
        if manual_session_active(self.manual_lock):
            return "paused"
        want = settings.get_concurrency(conn, self.cfg.runs.concurrency)
        while not _stop and len(self.active()) < want:
            run = runs.claim_next(conn)
            if run is None:
                break
            self._start(run)
        return "busy" if self.active() else "idle"

    def _start(self, run: dict) -> None:
        t = threading.Thread(target=self._work, args=(run,), name=f"run-{run['id']}", daemon=True)
        with self._lock:
            self._threads[run["id"]] = t
        t.start()

    def _work(self, run: dict) -> None:
        conn = None
        try:
            conn = runs.connect(self.cfg.runs.runs_db)
            # the main loop keeps worker_state fresh for every run
            process_run(self.cfg, conn, run, claude_bin=self.claude_bin,
                        timeout_s=self.timeout_s, heartbeat=lambda: None,
                        on_limit=self._hit_limit)
        except Exception as e:  # noqa: BLE001 - a thread must never die silently
            print(f"worker run {run['id']} error: {e}", file=sys.stderr, flush=True)
        finally:
            if conn is not None:
                conn.close()

    def _hit_limit(self, when: datetime) -> None:
        with self._lock:
            if self.limit_until is None or when > self.limit_until:
                self.limit_until = when

    def stop_all(self) -> None:
        """Every running run sees the stop within STOP_POLL_S: killed, PDFs restored, failed."""
        global _stop
        _stop = True

    def join(self, timeout: float) -> None:
        end = time.monotonic() + timeout
        with self._lock:
            threads = list(self._threads.values())
        for t in threads:
            t.join(max(0.0, end - time.monotonic()))


def _on_sigterm(signum, frame) -> None:
    """Only asks to stop: each run thread sees it within STOP_POLL_S, kills its run (within
    KILL_GRACE_S), restores PDFs and finishes it failed, well inside Docker's 30 s grace."""
    global _stop
    _stop = True


def _write_state(conn, outcome: str, pool: "Pool") -> None:
    active = pool.active()
    state = {"paused": "paused_manual", "limit": "limit_wait"}.get(outcome) \
        or ("running" if active else "idle")
    until = pool.limit_until if outcome == "limit" else None
    runs.set_worker_state(conn, state, active=active,
                          limit_until=until.isoformat(timespec="seconds") if until else None)


def _claude_version(claude_bin: str) -> str:
    """`claude --version` for the start-up log line, so a run that breaks after a
    rebuild can be matched to the CLI version. Never raises."""
    try:
        out = subprocess.run([claude_bin, "--version"], capture_output=True, text=True,
                             timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        return f"claude version unknown ({e})"
    lines = (out.stdout or out.stderr or "").strip().splitlines()
    if out.returncode != 0 or not lines:
        return f"claude version unknown (exit {out.returncode})"
    return f"claude {lines[0].strip()}"


def main(argv: Optional[list] = None) -> None:
    cfg = load_config()
    plugins.start(cfg)  # held for the worker's life as plugins.current()
    conn = runs.connect(cfg.runs.runs_db)
    runs.recover_orphans(conn)
    resume_store.recover(conn)
    answer_tasks.recover(conn)
    claude_bin = env.get("CLAUDE_BIN") or "claude"
    print(f"worker: {_claude_version(claude_bin)}", file=sys.stderr, flush=True)
    manual_lock = env.get("MANUAL_LOCK") or DEFAULT_MANUAL_LOCK
    timeout_s = cfg.runs.run_timeout_minutes * 60
    signal.signal(signal.SIGTERM, _on_sigterm)
    pool = Pool(cfg, claude_bin=claude_bin, manual_lock=manual_lock, timeout_s=timeout_s)
    # Resume drafts and backups: one job at a time in its own thread, outside the run pool,
    # ticked before Pool.fill's gates so a by-hand check never waits on the usage limit.
    resume_jobs = resume_worker.ResumeJobs(cfg, claude_bin=claude_bin, manual_lock=manual_lock,
                                           pool=pool, should_stop=lambda: _stop)
    tidy = memory_tidy.TidyJob(
        cfg, pool=pool, say=lambda m: print(f"worker: {m}", file=sys.stderr, flush=True),
        runner_factory=lambda: memory_tidy.claude_runner(
            cfg, claude_bin, min(timeout_s, 600), should_stop=lambda: _stop))
    answers = answer_tasks.AnswerJobs(
        cfg, pool=pool, manual_lock=manual_lock,
        say=lambda m: print(f"worker: {m}", file=sys.stderr, flush=True),
        runner_factory=lambda: memory_tidy.claude_runner(
            cfg, claude_bin, min(timeout_s, 600), should_stop=lambda: _stop, name="answers"))
    login_at = None
    first_login = True
    while not _stop:
        if login_at is None or time.monotonic() - login_at >= LOGIN_CHECK_S:
            login_at = time.monotonic()
            _report_login_now(conn, first=first_login)
            first_login = False
        try:
            try:
                resume_jobs.tick(conn)
            except Exception as e:  # noqa: BLE001 - never block tailoring runs
                print(f"worker resume error: {e}", file=sys.stderr, flush=True)
            outcome = pool.fill(conn)
            _write_state(conn, outcome, pool)
            # answers-only tasks hold their job in autopilot's queue, so they start right away
            try:
                answers.tick(conn)
            except Exception as e:  # noqa: BLE001 - never block tailoring runs
                print(f"worker answers error: {e}", file=sys.stderr, flush=True)
            # memory tidy: only when the queue is idle (fill said so: no run going, none queued,
            # no usage-limit wait, no manual session) and no resume job is using Claude
            try:
                tidy.start(conn, idle=outcome == "idle" and not resume_jobs.busy())
            except Exception as e:  # noqa: BLE001 - never block tailoring runs
                print(f"worker memory tidy error: {e}", file=sys.stderr, flush=True)
        except Exception as e:  # noqa: BLE001 - keep the loop alive
            print(f"worker loop error: {e}", file=sys.stderr, flush=True)
            outcome = "idle"
        if outcome in ("busy", "limit"):
            _sleep(BUSY_SLEEP_S)
        elif outcome == "paused":
            _sleep(PAUSED_SLEEP_S)
        else:
            _sleep(IDLE_SLEEP_S)
    pool.stop_all()
    pool.join(25)
    resume_jobs.join(5)
    tidy.join(5)
    answers.join(5)
    try:
        runs.set_worker_state(conn, "offline")
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    main()
