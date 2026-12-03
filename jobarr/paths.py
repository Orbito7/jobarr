"""Pick the database file to open when a file was renamed (jobhub.db -> jobarr.db,
jobwatch.db -> jobs.db). It only looks. It never creates, moves or copies a file."""

from __future__ import annotations

import logging
import os

log = logging.getLogger("jobarr.paths")
_warned: set[tuple[str, str]] = set()


def resolve_db(configured: str, legacy_names: tuple[str, ...]) -> str:
    """The file to use for `configured`.

    A `configured` file that exists always wins. Otherwise the first legacy name that
    exists in the same folder wins, so an install that predates the rename keeps its
    data. With neither, the result is `configured`, so a new install gets the new name.

    When `configured` and a legacy file both exist, `configured` is used and one warning
    (once per pair) names both files."""
    folder = os.path.dirname(configured)
    if os.path.exists(configured):
        for name in legacy_names:
            old = os.path.join(folder, name)
            if old != configured and os.path.exists(old) and (configured, old) not in _warned:
                _warned.add((configured, old))
                log.warning("Both %s and %s exist. Jobarr uses %s and ignores %s. "
                            "Move or delete the one you do not want.",
                            configured, old, configured, old)
        return configured
    for name in legacy_names:
        candidate = os.path.join(folder, name)
        if os.path.exists(candidate):
            return candidate
    return configured
