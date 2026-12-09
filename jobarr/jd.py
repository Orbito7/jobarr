"""Slug + job-description extraction.

JD text comes out of a jobwatch row's `raw` JSON. A pasted text wins, then a cached
fetch, then an extension job's own description, then the board plug-in's `job_text`. A job
with none of those (a Simplify listing) has its link fetched (`jd_fetch`), and the result
is cached.
"""

from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

from jobarr.feed import db as jw_db
from jobarr.feed.config import find_target

from . import plugins
from .html_text import strip_html
from .slug import slugify  # noqa: F401  (re-exported for existing importers)


log = logging.getLogger(__name__)

PLACEHOLDER = "PASTE JD HERE"


def _strip_html(raw_html: str) -> str:
    """Plain text from HTML. Greenhouse stores its `content` HTML-entity-escaped
    (e.g. `&lt;h2&gt;`), so unescape once before handing to jobwatch's stripper,
    which is otherwise a no-op on already-plain text."""
    if not raw_html:
        return ""
    return strip_html(html.unescape(raw_html))


@dataclass
class ExtractedJD:
    text: str
    source: str          # e.g. "jobwatch:greenhouse"
    needs_paste: bool     # True when no JD is available (placeholder written)
    reason: str = ""      # why a link fetch gave nothing, when it was tried


# Key under which a description the user pasted for a job is cached in that
# job's `raw` JSON (additive; read before any per-ATS field).
PASTED_KEY = "jobhub_pasted_description"


def _raw(row: Any) -> dict:
    try:
        raw = json.loads(row["raw"] or "{}")
    except (ValueError, TypeError):
        raw = {}
    return raw if isinstance(raw, dict) else {}


# Key under which a description fetched for a job is cached in that job's `raw` JSON
# (additive; read after a pasted description).
CACHED_KEY = "jobarr_text"


def _generic_text(raw: dict) -> str:
    """The usual field names, for a source with no loaded plug-in."""
    return (
        (raw.get("descriptionPlain") or "").strip()
        or _strip_html(raw.get("description") or raw.get("content") or "")
    )


def _job_text(row: Any, raw: dict, ats: str, target: Optional[dict], offline: bool) -> Optional[str]:
    """The job's text, in this order: a pasted text, a cached fetch, an extension job's own
    description, then its board plug-in's `job_text`. "" means none; None means "not
    fetched yet" (only when `offline`)."""
    for key in (PASTED_KEY, CACHED_KEY):
        cached = raw.get(key)
        if isinstance(cached, str) and cached.strip():
            return cached.strip()
    if isinstance(raw.get(ats), dict):
        # A job an adapter brought in (its data under raw[<its key>]): the description it
        # composed at intake, used as it is.
        return (raw.get("description") or "").strip()
    loaded = plugins.current().get(ats)
    fn = getattr(loaded.plugin, "job_text", None) if loaded else None
    if not callable(fn):
        return (_generic_text(raw) or "").strip()
    try:
        text = fn(plugins.stored_job(row), target, offline=offline)
    except Exception as exc:  # noqa: BLE001 - a failing plug-in means no text, not a crash
        log.warning("plugin %s job_text failed: %s", ats, exc)
        return ""
    if text is None:
        return None
    return text.strip() if isinstance(text, str) else ""


def _row_url(row: Any) -> str:
    try:
        return (row["url"] or "").strip()
    except (KeyError, IndexError, TypeError):
        return ""


def _can_fetch_link(row: Any, raw: dict, ats: str) -> bool:
    """A job with a link and no data of an adapter: its link may hold the description."""
    return bool(_row_url(row)) and not isinstance(raw.get(ats), dict)


def has_description(row: Any) -> Optional[bool]:
    """Whether a JD is available from cached data alone. None for a job whose
    description hasn't been fetched yet (Prepare will try)."""
    ats = (row["ats"] or "").lower()
    text = _job_text(row, _raw(row), ats, None, True)
    if text is None:
        return None
    if not text and _can_fetch_link(row, _raw(row), ats):
        return None  # Prepare will try the link
    return bool(text)


def store_pasted(cfg, row: Any, text: str) -> bool:
    """Cache a pasted JD into the job's `raw` JSON (additive only). Refuses,
    returning False, when `raw` holds something that isn't a JSON object:
    rewriting it would lose that data."""
    stored = row["raw"] or ""
    raw = _raw(row)
    if stored.strip() and not raw and stored.strip() != "{}":
        return False
    raw[PASTED_KEY] = text
    conn = jw_db.connect(cfg.db_path)
    try:
        jw_db.update_raw(conn, row["ats"], row["company"], row["job_id"], json.dumps(raw))
    finally:
        conn.close()
    return True


def extract_jd(row: Any, cfg) -> ExtractedJD:
    """Best-effort JD text for a jobwatch row. A pasted JD wins. When the board's plug-in
    has to fetch the text (Workday), the text is cached back into `raw`. A source with
    no JD (Simplify) has its link fetched and the text cached; when that gives nothing it
    gets a placeholder, needs_paste=True and the reason."""
    ats = (row["ats"] or "").lower()
    raw = _raw(row)
    source = f"jobwatch:{ats}"
    text = _job_text(row, raw, ats, None, True)

    if text is None:
        target = find_target(cfg.companies_path, ats, row["company"])
        text = (_job_text(row, raw, ats, target, False) or "").strip()
        if text:
            # Cache back into raw so we don't refetch (additive only).
            raw[CACHED_KEY] = text
            conn = jw_db.connect(cfg.db_path)
            try:
                jw_db.update_raw(
                    conn, row["ats"], row["company"], row["job_id"], json.dumps(raw),
                )
            finally:
                conn.close()

    text = (text or "").strip()
    reason = ""
    if not text and _can_fetch_link(row, raw, ats):
        from . import jd_fetch  # lazy: only a job with no text gets here

        got = jd_fetch.fetch_description(row)
        text, reason = got.text, got.reason
        if text:
            source = f"link:{got.source}"
            raw[CACHED_KEY] = text
            conn = jw_db.connect(cfg.db_path)
            try:
                jw_db.update_raw(
                    conn, row["ats"], row["company"], row["job_id"], json.dumps(raw),
                )
            finally:
                conn.close()
    if not text:
        return ExtractedJD(text=PLACEHOLDER, source=source, needs_paste=True, reason=reason)
    return ExtractedJD(text=text, source=source, needs_paste=False)
