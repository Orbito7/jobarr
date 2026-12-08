"""Which job board a job is applied on (not which plug-in brought it in). Stdlib only."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlsplit

BOARDS = ("greenhouse", "lever", "ashby", "workday", "other")
BOARD_LABELS = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby",
                "workday": "Workday", "other": "Other"}
AUTOPILOT_BOARDS = ("greenhouse", "lever", "ashby")

_HOSTS = (
    ("greenhouse", re.compile(r"^(job-boards|boards)(\.eu)?\.greenhouse\.io$")),
    ("lever", re.compile(r"^jobs(\.eu)?\.lever\.co$")),
    ("ashby", re.compile(r"^jobs\.ashbyhq\.com$")),
    ("workday", re.compile(r"^([^.]+\.)*myworkdayjobs\.com$")),
)


def board_for(ats: Optional[str], url: Optional[str]) -> str:
    """The board for a job: its `ats` when that is a known board, else the url's host."""
    if ats in ("greenhouse", "lever", "ashby", "workday"):
        return ats
    try:
        host = (urlsplit(url).hostname or "").lower() if isinstance(url, str) else ""
    except ValueError:
        host = ""
    for name, pat in _HOSTS:
        if pat.match(host):
            return name
    return "other"
