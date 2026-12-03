"""Orchestrates the board plug-ins, upserts to DB, marks closed only after a complete fetch.

Core, not the plug-in, decides what is stored: it sets each job's `ats` (and, for a board
that needs a target, its `company`), drops jobs with no id and keeps the first of a repeated
id. A plug-in that raises or returns junk gives that source a failed result; nothing closes
and the poll goes on."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from .. import plugins
from ..job_model import Job, PartialFetch
from . import db
from .config import Company, CompanyRegistry, Settings


log = logging.getLogger(__name__)

# A company that had active jobs and now returns none keeps them until it
# has returned none for this long. One odd answer must not close a company.
EMPTY_GRACE_HOURS = 24


@dataclass
class PollResult:
    company_key: str          # "greenhouse/stripe" or "simplify"
    ok: bool
    count: int = 0
    inserted: int = 0
    updated: int = 0
    closed: int = 0
    pages: int = 0            # unused since plug-ins fetch alone; kept for the result shape
    elapsed: float = 0.0      # fetch wall-clock seconds
    error: str = ""


def load_plugins():
    """Load the plug-ins for a feed process: no migrations. It reads the app YAML only for
    `adapters_dir` and the plug-in settings. With no app YAML (or one that fails to load)
    only the built-in plug-ins load."""
    from ..config import load_config
    try:
        cfg = load_config()
    except FileNotFoundError as exc:  # the feed runs without the app's config
        log.info("plugins: no usable app config (%s); loading the built-in plug-ins only", exc)
        cfg = SimpleNamespace(adapters_dir="", adapters={}, raw={})
    except Exception as exc:  # noqa: BLE001 - a config that exists but is broken is worth a warning
        log.warning("plugins: the app config failed to load (%s); loading the built-in plug-ins only", exc)
        cfg = SimpleNamespace(adapters_dir="", adapters={}, raw={})
    return plugins.load(cfg)


def feed_target(loaded, settings: Settings) -> dict:
    """The target of a plug-in that is a feed of its own (`needs_target = False`)."""
    urls = []
    if loaded.key == "simplify":
        urls = list(settings.simplify_urls)
    urls = urls or list(getattr(loaded.plugin, "default_urls", None) or [])
    return {"key": loaded.key, "name": loaded.label, "urls": urls}


def _is_feed(loaded) -> bool:
    return getattr(loaded.plugin, "needs_target", True) is False


def poll_all(
    conn,
    registry: CompanyRegistry,
    settings: Settings,
    on_result=None,
    reg=None,
) -> list[PollResult]:
    """Poll every company and feed with the loaded plug-ins (`reg`, else the process's).

    `on_result(result)` fires as each source finishes, so callers can print
    live rather than waiting for the whole cycle.
    """
    reg = reg if reg is not None else plugins.current()
    results: list[PollResult] = []
    off = db.disabled_plugins(conn)  # read once per cycle
    for company in registry.companies:
        r = _poll_company(conn, company, reg, off)
        results.append(r)
        if on_result is not None:
            on_result(r)
    for feed in registry.feeds:
        r = _poll_feed(conn, feed, settings, reg, off)
        results.append(r)
        if on_result is not None:
            on_result(r)
    return results


def _empty_is_believable(conn, ats: str, company_key: str) -> tuple[bool, int]:
    """Whether an empty fetch may close this company's jobs, and how many are active."""
    active, newest = db.active_summary(conn, ats, company_key)
    if active == 0:
        return True, 0
    try:
        seen = datetime.fromisoformat(newest)
    except ValueError:
        return False, active
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    quiet_for = datetime.now(timezone.utc) - seen
    return quiet_for >= timedelta(hours=EMPTY_GRACE_HOURS), active


def _clean(loaded, jobs, target: dict, *, standalone: bool) -> list[Job]:
    """What core keeps of a plug-in's return. Raises TypeError for anything that is not a
    list of Job. Sets `ats` (and `company` for a board with a target), drops empty ids and
    keeps the first job of each id (of each (company, id) for a standalone feed)."""
    if not isinstance(jobs, (list, tuple)) or not all(isinstance(j, Job) for j in jobs):
        raise TypeError(f"{loaded.key}: the plug-in must return a list of Job, "
                        f"got {type(jobs).__name__}")
    out: list[Job] = []
    seen: set = set()
    for j in jobs:
        j.ats = loaded.key
        if not standalone:
            j.company = target["key"]
        if j.job_id is not None and not isinstance(j.job_id, str):
            j.job_id = str(j.job_id)
        if not j.job_id or not j.job_id.strip() or not j.company:
            continue
        ident = (j.company, j.job_id) if standalone else j.job_id
        if ident in seen:
            continue
        seen.add(ident)
        out.append(j)
    return out


def _poll_source(conn, loaded, target: dict, key: str, *, standalone: bool) -> PollResult:
    """Fetch one source with its plug-in and store the result. Never raises."""
    ats = loaded.key
    started = time.monotonic()
    try:
        jobs = _clean(loaded, loaded.plugin.fetch(target), target, standalone=standalone)
    except PartialFetch as exc:
        try:
            kept = _clean(loaded, exc.jobs, target, standalone=standalone)
        except Exception as bad:  # noqa: BLE001
            log.warning("%s: partial fetch returned junk: %s", key, bad)
            return PollResult(company_key=key, ok=False, elapsed=time.monotonic() - started,
                              error=str(bad))
        log.warning("%s: partial fetch: %s", key, exc)
        inserted, updated = db.upsert_jobs(conn, kept)
        return PollResult(
            company_key=key,
            ok=False,
            count=len(kept),
            inserted=inserted,
            updated=updated,
            elapsed=time.monotonic() - started,
            error=f"{exc}; nothing closed",
        )
    except BaseException as exc:  # noqa: BLE001 - any plug-in failure (even SystemExit) is that source's
        if isinstance(exc, KeyboardInterrupt):
            raise
        log.warning("%s: fetch failed: %s", key, exc)
        return PollResult(company_key=key, ok=False, elapsed=time.monotonic() - started,
                          error=str(exc) or type(exc).__name__)
    elapsed = time.monotonic() - started
    if standalone:
        if not jobs:
            # A feed that answers with nothing is treated like a failed fetch:
            # closing on it would close every row of that source at once.
            return PollResult(company_key=key, ok=False, elapsed=elapsed,
                              error=f"{ats} returned no listings; nothing closed")
    elif not jobs:
        believable, active = _empty_is_believable(conn, ats, target["key"])
        if not believable:
            log.warning("%s: returned 0 jobs but %d are active; not closing", key, active)
            return PollResult(
                company_key=key,
                ok=False,
                elapsed=elapsed,
                error=(
                    f"returned 0 jobs but {active} are active; not closing "
                    f"(they close after {EMPTY_GRACE_HOURS}h of empty results)"
                ),
            )
    inserted, updated = db.upsert_jobs(conn, jobs)
    if standalone:
        # Company slugs come from the feed and change over time, so close by
        # the whole feed: any row of this source that this fetch did not contain.
        closed = db.close_unseen(conn, ats, [(j.company, j.job_id) for j in jobs])
    else:
        closed = db.mark_closed(conn, ats, target["key"], [j.job_id for j in jobs])
    return PollResult(company_key=key, ok=True, count=len(jobs), inserted=inserted,
                      updated=updated, closed=closed, elapsed=elapsed)


SKIPPED_OFF = "skipped: plug-in is off"


def _poll_company(conn, company: Company, reg=None, off=frozenset()) -> PollResult:
    reg = reg if reg is not None else plugins.current()
    key = f"{company.ats}/{company.key}"
    loaded = reg.get(company.ats)
    if loaded is None or not plugins.is_board(loaded):
        return PollResult(company_key=key, ok=False, error=f"no plug-in for {company.ats}")
    if _is_feed(loaded):
        return PollResult(company_key=key, ok=False,
                          error=f"{company.ats} is a feed, not a company board")
    if loaded.key in off:
        return PollResult(company_key=key, ok=False, error=SKIPPED_OFF)
    return _poll_source(conn, loaded, company.as_dict(), key, standalone=False)


def _poll_feed(conn, feed: str, settings: Settings, reg=None, off=frozenset()) -> PollResult:
    reg = reg if reg is not None else plugins.current()
    loaded = reg.get(feed)
    if loaded is None or not plugins.is_board(loaded):
        return PollResult(company_key=feed, ok=False, error=f"no plug-in for {feed}")
    if not _is_feed(loaded):
        return PollResult(company_key=feed, ok=False,
                          error=f"{feed} needs a company, not a feed")
    if loaded.key in off:
        return PollResult(company_key=feed, ok=False, error=SKIPPED_OFF)
    return _poll_source(conn, loaded, feed_target(loaded, settings), feed, standalone=True)
