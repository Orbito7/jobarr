"""Pure filter functions applied to DB rows at display/notify time only."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import yaml


log = logging.getLogger(__name__)


@dataclass
class Filters:
    include_title: list[str] = field(default_factory=list)
    exclude_title: list[str] = field(default_factory=list)
    include_location: list[str] = field(default_factory=list)
    exclude_location: list[str] = field(default_factory=list)
    include_company: list[str] = field(default_factory=list)
    exclude_company: list[str] = field(default_factory=list)
    posted_within_days: int = 0
    status: str = "active"


class FilterConfigError(ValueError):
    """filters.yml says something the loader will not guess at."""


_LIST_KEYS = (
    "include_title",
    "exclude_title",
    "include_location",
    "exclude_location",
    "include_company",
    "exclude_company",
)
_KNOWN_KEYS = _LIST_KEYS + ("posted_within_days", "status")
_STATUSES = ("active", "closed", "all")


def load_filters(path: str | os.PathLike) -> Filters:
    """Load filters.yml. A missing or empty file means no filters.

    Anything unclear raises FilterConfigError rather than loading as "no
    filter": an empty filter matches every job, so a silent fallback would
    announce everything. The one thing accepted beyond a list is a plain
    string, read as a one-item list.
    """
    p = Path(path)
    if not p.exists():
        return Filters()
    try:
        with open(p) as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise FilterConfigError(f"{path}: not valid YAML: {exc}") from exc
    if data is None:
        return Filters()
    if not isinstance(data, dict):
        raise FilterConfigError(
            f"{path}: expected `key: value` lines at the top level, got a {type(data).__name__}"
        )
    unknown = sorted(str(k) for k in data if k not in _KNOWN_KEYS)
    if unknown:
        raise FilterConfigError(
            f"{path}: unknown key(s): {', '.join(unknown)}. Known keys: {', '.join(_KNOWN_KEYS)}"
        )

    def as_list(key: str) -> list[str]:
        raw = data.get(key)
        if raw is None:
            return []
        if isinstance(raw, str):
            raw = [raw] if raw.strip() else []
        if not isinstance(raw, list):
            raise FilterConfigError(
                f"{path}: {key} must be a list of patterns, got {raw!r}"
            )
        out: list[str] = []
        for item in raw:
            if item is None:
                continue
            if isinstance(item, (list, dict)):
                raise FilterConfigError(
                    f"{path}: {key} must be a flat list of patterns, got {item!r} inside it"
                )
            out.append(str(item))
        return out

    days = data.get("posted_within_days")
    if days is None:
        days = 0
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        raise FilterConfigError(
            f"{path}: posted_within_days must be a whole number of days "
            f"(0 = no limit), got {days!r}"
        )

    status = data.get("status")
    if status is None:
        status = "active"
    if status not in _STATUSES:
        raise FilterConfigError(
            f"{path}: status must be one of {', '.join(_STATUSES)}, got {status!r}"
        )

    return Filters(
        include_title=as_list("include_title"),
        exclude_title=as_list("exclude_title"),
        include_location=as_list("include_location"),
        exclude_location=as_list("exclude_location"),
        include_company=as_list("include_company"),
        exclude_company=as_list("exclude_company"),
        posted_within_days=days,
        status=status,
    )


def _match_any(patterns: Iterable[str], text: str) -> bool:
    text_lower = text.lower()
    for pat in patterns:
        if not pat:
            continue
        try:
            if re.search(pat, text, flags=re.IGNORECASE):
                return True
        except re.error:
            log.warning("filters: bad regex %r, using substring fallback", pat)
            if pat.lower() in text_lower:
                return True
    return False


def _first_seen_within_days(row: Any, days: int) -> bool:
    if days <= 0:
        return True
    first_seen = _row_get(row, "first_seen") or ""
    if not first_seen:
        return True
    try:
        # Accept ISO with or without timezone.
        dt = datetime.fromisoformat(first_seen)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return dt >= cutoff


def _row_get(row: Any, key: str, default: str = "") -> str:
    if isinstance(row, dict):
        return str(row.get(key) or default)
    try:
        return str(row[key] or default)
    except (KeyError, IndexError, TypeError):
        return default


def apply(rows: Iterable[Any], f: Filters) -> list:
    """Apply filters to any iterable of dict-like/Row rows."""
    out = []
    for row in rows:
        status = _row_get(row, "status")
        if f.status and f.status != "all" and status != f.status:
            continue

        title = _row_get(row, "title")
        location = _row_get(row, "location")
        company = _row_get(row, "company")
        company_name = _row_get(row, "company_name")

        if f.include_title and not _match_any(f.include_title, title):
            continue
        if f.exclude_title and _match_any(f.exclude_title, title):
            continue
        if f.include_location and not _match_any(f.include_location, location):
            continue
        if f.exclude_location and _match_any(f.exclude_location, location):
            continue
        if f.include_company:
            haystack = f"{company}\n{company_name}"
            if not _match_any(f.include_company, haystack):
                continue
        if f.exclude_company:
            haystack = f"{company}\n{company_name}"
            if _match_any(f.exclude_company, haystack):
                continue
        if not _first_seen_within_days(row, f.posted_within_days):
            continue
        out.append(row)
    return out
