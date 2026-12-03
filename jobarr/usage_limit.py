"""Spotting the Claude usage-limit message in a run's output, and when the limit resets.
Stdlib only (the worker uses it).

Seen forms: the old CLI's "Claude AI usage limit reached|<unix seconds>", and newer ones like
"5-hour limit reached ∙ resets 3pm (America/Los_Angeles)" or "You've hit your limit · resets
3:30pm (America/Los_Angeles)"."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_WAIT = timedelta(minutes=30)

_LIMIT = re.compile(r"usage limit reached|hit your limit|limit reached.*\bresets?\b", re.I)
_EPOCH = re.compile(r"\|\s*(\d{9,11})\b")
_WALL = re.compile(r"\bresets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)\b(?:\s*\(([^)]+)\))?", re.I)


def _zone(name: Optional[str]) -> tzinfo:
    if name:
        try:
            return ZoneInfo(name.strip())
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def detect(text: str, now: datetime) -> Optional[datetime]:
    """None unless `text` is a usage-limit message; else when it resets (UTC), or
    `now` + 30 min when the message gives no time. `now` is timezone-aware."""
    if not text or not _LIMIT.search(text):
        return None
    m = _EPOCH.search(text)
    if m:
        return datetime.fromtimestamp(int(m.group(1)), timezone.utc)
    m = _WALL.search(text)
    if m:
        hour, minute = int(m.group(1)) % 12, int(m.group(2) or 0)
        if m.group(3).lower() == "pm":
            hour += 12
        if minute < 60:
            tz = _zone(m.group(4))
            local = now.astimezone(tz)
            at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if at <= local:
                at += timedelta(days=1)
            return at.astimezone(timezone.utc)
    return now.astimezone(timezone.utc) + DEFAULT_WAIT
