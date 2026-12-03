"""Discover boards referenced by already-stored jobs.

The SimplifyJobs feed (and other sources) carry apply URLs that point straight
at other companies' boards. This module finds the http(s) links in each job's `url`
and `raw`, and asks every loaded board plug-in's `detect` whether a link is one of its
boards. Pure text-scanning here; the live verification lives in the CLI.
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

_LINK = re.compile(r"https?://[^\s\"'<>\\]+")


def links_in(text: str) -> list[str]:
    return _LINK.findall(text or "")


def extract_from_text(text: str, boards) -> dict[tuple[str, str], dict]:
    """{(plugin key, target key): target} for every board `boards` (loaded plug-ins) finds
    in the links of `text`. A plug-in whose `detect` raises finds nothing."""
    found: dict[tuple[str, str], dict] = {}
    for link in links_in(text):
        for loaded in boards:
            detect = getattr(loaded.plugin, "detect", None)
            if not callable(detect):
                continue
            try:
                target = detect(link)
            except Exception as exc:  # noqa: BLE001 - one bad plug-in is no match
                log.warning("plugin %s detect failed: %s", loaded.key, exc)
                continue
            if isinstance(target, dict) and target.get("key"):
                found.setdefault((loaded.key, str(target["key"])), target)
    return found


def scan_rows(rows, boards) -> dict[tuple[str, str], dict]:
    """Scan job rows' url + raw fields.

    Returns {(plugin key, target key lowercased): target}, deduped case-insensitively,
    keeping the first-seen target (and so its casing) of each.
    """
    candidates: dict[tuple[str, str], dict] = {}
    for row in rows:
        text = f"{row['url'] or ''} {row['raw'] or ''}"
        for (plugin_key, key), target in extract_from_text(text, boards).items():
            candidates.setdefault((plugin_key, key.lower()), target)
    return candidates


def pick_new(scanned: dict, existing: set[tuple[str, str]]) -> list[tuple[str, dict]]:
    """Drop what is in `existing` (a set of (plugin key, target key lowercased)). Returns a
    sorted list of (plugin key, target)."""
    out = [(plugin_key, target) for (plugin_key, key), target in scanned.items()
           if (plugin_key, key) not in existing]
    out.sort(key=lambda t: (t[0], str(t[1]["key"]).lower()))
    return out


def new_candidates(rows, existing: set[tuple[str, str]], boards) -> list[tuple[str, str]]:
    """The (plugin key, target key) pairs found in `rows` that are not in `existing`."""
    return [(p, str(t["key"])) for p, t in pick_new(scan_rows(rows, boards), existing)]
