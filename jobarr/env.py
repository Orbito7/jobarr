"""Settings from the environment: JOBARR_<name> first, then the old JOBHUB_<name>.

An install from before the rename keeps working with its old .env. The feed webhook
also has an older name, JOBWATCH_WEBHOOK. The first name that is set and not empty
wins; if none is, `default` is returned.
"""

from __future__ import annotations

import os

PREFIXES = ("JOBARR_", "JOBHUB_")
LEGACY = {"FEED_WEBHOOK": "JOBWATCH_WEBHOOK"}


def get(suffix: str, default: str | None = None) -> str | None:
    names = [p + suffix for p in PREFIXES]
    if suffix in LEGACY:
        names.append(LEGACY[suffix])
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return default
