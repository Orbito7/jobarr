"""GitHub backup of the master resume: the worker commits every version not yet backed up,
in order, one commit per version, to a local clone under resume_dir/backup, then pushes.
A failed push keeps the local commits (history is never lost) and retries after 10 minutes.
Nothing ever pulls from the backup repo. Stdlib only; runs in the claude-code container
(git and the deploy key live there)."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from . import resume_store, settings

COMMITTED_KEY = "resume_backup_committed_id"
ERROR_KEY = "resume_backup_error"
FAILED_AT_KEY = "resume_backup_failed_at"
RETRY_AFTER = timedelta(minutes=10)
MASTER_FILE = "master.tex"


def _committed(conn) -> int:
    v = settings.get_value(conn, COMMITTED_KEY)
    return int(v) if v else 0


def pending(conn) -> bool:
    top = conn.execute("SELECT MAX(id) FROM resume_versions").fetchone()[0] or 0
    return top > _committed(conn) or settings.get_value(conn, ERROR_KEY) is not None


def due(cfg, conn, now: datetime) -> bool:
    if not cfg.runs.backup_remote or not pending(conn):
        return False
    failed_at = settings.get_value(conn, FAILED_AT_KEY)
    if failed_at:
        try:
            return now >= datetime.fromisoformat(failed_at) + RETRY_AFTER
        except ValueError:
            return True
    return True


def _git(work: Path, *args: str, timeout_s: float, git: str = "git") -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    return subprocess.run([git, "-C", str(work), *args], capture_output=True, text=True,
                          timeout=timeout_s, env=env)


def _fail(p: subprocess.CompletedProcess, what: str) -> str:
    lines = (p.stderr or p.stdout or "").strip().splitlines()
    return (lines[-1].strip() if lines else f"git {what} failed")[:300]


def run_backup(cfg, conn, *, git: str = "git", timeout_s: float = 60) -> Optional[str]:
    """Commit and push; None when pushed (or no backup configured), else the error line."""
    remote = cfg.runs.backup_remote
    if not remote:
        return None
    work = resume_store.resume_dir(cfg) / "backup"
    try:
        if not (work / ".git").is_dir():
            work.mkdir(parents=True, exist_ok=True)
            for args in (("init", "-q", "-b", "main"), ("remote", "add", "origin", remote)):
                p = _git(work, *args, timeout_s=timeout_s, git=git)
                if p.returncode != 0:
                    return _record_error(conn, _fail(p, args[0]))
        rows = conn.execute("SELECT id, content, source, note FROM resume_versions"
                            " WHERE id > ? ORDER BY id", (_committed(conn),)).fetchall()
        for r in rows:
            (work / MASTER_FILE).write_text(r["content"], encoding="utf-8")
            msg = f"v{r['id']} · {r['source']}: {r['note'] or '(no note)'}"
            for args in (("add", MASTER_FILE),
                         ("-c", "user.name=jobhub", "-c", "user.email=jobhub@localhost",
                          "commit", "-q", "--allow-empty", "-m", msg)):
                p = _git(work, *args, timeout_s=timeout_s, git=git)
                if p.returncode != 0:
                    return _record_error(conn, _fail(p, args[-1]))
            settings.set_value(conn, COMMITTED_KEY, str(r["id"]))
        p = _git(work, "push", "-q", "origin", "main", timeout_s=timeout_s, git=git)
        if p.returncode != 0:
            return _record_error(conn, _fail(p, "push"))
    except (OSError, subprocess.TimeoutExpired) as e:
        return _record_error(conn, f"backup failed: {e}"[:300])
    settings.set_value(conn, ERROR_KEY, None)
    settings.set_value(conn, FAILED_AT_KEY, None)
    return None


def _record_error(conn, err: str) -> str:
    settings.set_value(conn, ERROR_KEY, err)
    settings.set_value(conn, FAILED_AT_KEY,
                       datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return err
