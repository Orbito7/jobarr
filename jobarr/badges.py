"""Heuristic badge data for the jobs table — a read-only presentation layer.

The badges are derived entirely from jobwatch's `filters.yml`:

* **skill-match** — the job title matches one or more `include_title` patterns
  (e.g. "intern", "co-op", "new grad"). A positive signal.
* **red-flag** — the job matches an `exclude_*` pattern (title/location/company).
  These are the postings jobwatch's CLI would normally hide; we surface them so
  the user can *see* why, and optionally hide them.

Matching reuses jobwatch's own matcher (`jobwatch.filters._match_any`) so the
semantics (case-insensitive regex, substring fallback) are identical to the CLI.
Nothing here writes, filters out, or otherwise changes existing behavior — it
only annotates rows that are already being returned.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from jobarr.feed.filters import Filters, _match_any


def _row_get(row: Any, key: str) -> str:
    if isinstance(row, dict):
        return str(row.get(key) or "")
    try:
        return str(row[key] or "")
    except (KeyError, IndexError, TypeError):
        return ""


def _matched(patterns: list[str], text: str) -> list[str]:
    """Return the subset of `patterns` that match `text`, using jobwatch's
    exact matcher one pattern at a time so we know *which* ones hit."""
    if not text:
        return []
    return [p for p in patterns if p and _match_any([p], text)]


@dataclass
class Badges:
    skill_match: list[str] = field(default_factory=list)  # matched include_title patterns
    red_flags: list[dict] = field(default_factory=list)   # {field, phrase}

    def as_dict(self) -> dict:
        return {"skill_match": self.skill_match, "red_flags": self.red_flags}


def compute(row: Any, fy: Filters) -> Badges:
    """Badges for a single job row given the loaded filters.yml."""
    title = _row_get(row, "title")
    location = _row_get(row, "location")
    company = _row_get(row, "company")
    company_name = _row_get(row, "company_name")

    skill_match = _matched(fy.include_title, title)

    red_flags: list[dict] = []
    for phrase in _matched(fy.exclude_title, title):
        red_flags.append({"field": "title", "phrase": phrase})
    for phrase in _matched(fy.exclude_location, location):
        red_flags.append({"field": "location", "phrase": phrase})
    # jobwatch matches exclude_company against "company\ncompany_name".
    company_hay = f"{company}\n{company_name}"
    for phrase in _matched(fy.exclude_company, company_hay):
        red_flags.append({"field": "company", "phrase": phrase})

    return Badges(skill_match=skill_match, red_flags=red_flags)
