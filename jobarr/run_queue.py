"""Queueing a headless /apply-auto run for a stored job, shared by /api/runs and /api/ext
so both go through one path."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from . import db, intake as intake_mod, plugins, profile, runs, settings, setup_state
from .config import Config
from .jd import extract_jd


class ProfileIncomplete(Exception):
    """Queuing waits for first-run setup (signed in to Claude; resume and Profile saved). The
    name and the 409 code `profile_incomplete` stay, because clients key on them; the message
    comes from setup_state.blocking."""


def require_profile(cfg, conn) -> None:
    if (message := setup_state.blocking(cfg, conn)) is not None:
        raise ProfileIncomplete(message)


def footer_for(cfg, conn, *, job_ats: Optional[str], asked: Optional[bool]) -> bool:
    """Whether a new run's resume gets the footer image. A source whose adapter requires it
    always gets it, so a missing image fails the run at claim time rather than dropping it."""
    if plugins.requires_footer(job_ats):
        return True
    if not profile.footer_path(cfg).is_file():
        return False
    if asked is not None:
        return bool(asked)
    return settings.get_bool(conn, settings.FOOTER_DEFAULT, False)


def parent_footer(parent: dict) -> bool:
    """A parent's footer for a run that continues it; NULL (a run from before the choice) had it."""
    return True if parent.get("footer") is None else bool(parent["footer"])


def relpath(cfg: Config, path: str) -> str:
    return os.path.relpath(os.path.realpath(path), str(Path(cfg.repo_path).resolve()))


def job_active(conn, key: tuple) -> bool:
    latest = runs.latest_by_job(conn).get(key)
    return bool(latest) and latest["status"] in ("queued", "running")


def load_job(cfg: Config, key: tuple):
    conn = db.read_conn(cfg.db_path)
    try:
        return db.get_job(conn, *key)
    finally:
        conn.close()


def enqueue_new_inbox(cfg: Config, conn, path: str, *, created: bool = True, **kwargs) -> int:
    """create_run for an inbox file. On any failure a file this request just wrote
    (`created`) is removed so no orphan is left behind; a reused file is kept, because
    another run may already use it."""
    try:
        return runs.create_run(conn, inbox_relpath=relpath(cfg, path), **kwargs)
    except BaseException:
        if created:
            try:
                os.unlink(path)
            except OSError:
                pass
        raise


def queue_job(cfg: Config, conn, key: tuple, row, *, force: bool, batch_id: Optional[str],
              pasted: Optional[str] = None, asked: Optional[bool] = None):
    """Write the inbox file and enqueue. Returns (run_id, None) or
    (None, extracted) when the posting has no JD. `pasted` is a JD the
    user supplied, used as-is. Raises ProfileIncomplete before touching anything when the
    Profile isn't filled in."""
    require_profile(cfg, conn)
    if pasted is not None:
        text, source = pasted, "pasted"
    else:
        extracted = extract_jd(row, cfg)
        if extracted.needs_paste:
            return None, extracted
        text, source = extracted.text, extracted.source
    result = intake_mod.create_intake(
        cfg, company=row["company_name"], title=row["title"], url=row["url"],
        jd_text=text, source=source,
    )
    rid = enqueue_new_inbox(
        cfg, conn, result.path, created=not result.reused, kind="apply",
        company=row["company_name"], title=row["title"],
        job=dict(zip(("ats", "company", "job_id"), key)),
        force=force, batch_id=batch_id,
        footer=footer_for(cfg, conn, job_ats=key[0], asked=asked),
    )
    return rid, None
