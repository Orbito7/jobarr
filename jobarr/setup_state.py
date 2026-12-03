"""First-run setup: the three steps Home shows a new install, and what blocks a run until they
are done. Stdlib only (the worker imports CLAUDE_LOGIN and claude_login_state)."""

from __future__ import annotations

from pathlib import Path

from . import profile, resume_store, settings

CLAUDE_LOGIN = "worker.claude_login"  # settings key: "ok" | "missing"; absent = unknown
CLAUDE_LOGIN_STAMP = "worker.claude_login_stamp"  # credentials file's mtime when a run marked "missing"
TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
CREDENTIALS = Path(".claude") / ".credentials.json"  # under the worker's HOME

CLAUDE_HINT = "Run this once, sign in with /login, then /exit:"
CLAUDE_COMMAND = "docker compose -f deploy/compose.yaml --env-file .env exec claude-code claude"
RESUME_HINT = "Upload your resume as a PDF or paste its text. You'll check it before it's saved."
TRY_HINT = "Paste a job description to get a tailored resume and cover letter."
CLAUDE_FIRST = "Sign in to Claude first (see Home)."
RESUME_FIRST = "Add your resume and details first (see Home)."


def claude_login_state(home: Path, environ) -> str:
    """"ok" when a token is set or the login file is there and not empty, else "missing"."""
    if (environ.get(TOKEN_ENV) or "").strip():
        return "ok"
    try:
        if (Path(home) / CREDENTIALS).stat().st_size > 0:
            return "ok"
    except OSError:
        pass
    return "missing"


def credentials_stamp(home: Path) -> str:
    """The login file's modification time (ns) as text, or "none" when it is not there."""
    try:
        return str((Path(home) / CREDENTIALS).stat().st_mtime_ns)
    except OSError:
        return "none"


def _claude_done(conn) -> bool:
    return settings.get_value(conn, CLAUDE_LOGIN) != "missing"


def _resume_done(conn) -> bool:
    return (not resume_store.is_template(resume_store.live(conn))
            and profile.is_complete(profile.get(conn)))


def _try_done(conn) -> bool:
    return conn.execute("SELECT 1 FROM runs LIMIT 1").fetchone() is not None


def steps(cfg, conn) -> list[dict]:
    claude, resume, tried = _claude_done(conn), _resume_done(conn), _try_done(conn)
    return [
        {"key": "claude", "title": "Sign in to Claude", "done": claude,
         "hint": "" if claude else CLAUDE_HINT, "command": CLAUDE_COMMAND},
        {"key": "resume", "title": "Add your resume and details", "done": resume,
         "hint": "" if resume else RESUME_HINT},
        {"key": "try", "title": "Try it on a job", "done": tried,
         "hint": "" if tried else TRY_HINT},
    ]


def blocking(cfg, conn) -> str | None:
    """The message that refuses a run, or None when the first two steps are done."""
    if not _claude_done(conn):
        return CLAUDE_FIRST
    if not _resume_done(conn):
        return RESUME_FIRST
    return None
