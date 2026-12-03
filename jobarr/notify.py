"""Private notifications for events that need the user (logged out, PDFs ready).

Off unless JOBARR_PRIVATE_WEBHOOK (or the old JOBHUB_ name) is set. Deliberately never uses
the feed webhook: that Discord channel is shared with friends, and these
events concern the user's own accounts."""

from __future__ import annotations

import json
import urllib.request

from . import env


def notify_user(text: str) -> bool:
    url = env.get("PRIVATE_WEBHOOK", "").strip()
    if not url:
        return False
    req = urllib.request.Request(
        url,
        data=json.dumps({"content": text}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "jobarr"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception:  # noqa: BLE001 - a missed ping must never break the agent
        return False
