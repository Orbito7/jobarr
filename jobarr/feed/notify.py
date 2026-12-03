"""Discord webhook notifier. No-op if webhook is not configured."""

from __future__ import annotations

import logging
import time
from typing import Iterable

from .. import env, http


log = logging.getLogger(__name__)

MAX_BURST = 25
SLEEP_BETWEEN = 0.5


def _resolve_webhook(configured: str) -> str:
    return env.get("FEED_WEBHOOK") or configured or ""


def _row_get(row, key, default=""):
    if isinstance(row, dict):
        return row.get(key, default) or default
    try:
        return row[key] or default
    except (KeyError, IndexError, TypeError):
        return default


def _embed_for(row) -> dict:
    return {
        "embeds": [
            {
                "title": _row_get(row, "title")[:256],
                "url": _row_get(row, "url"),
                "description": (
                    f"**{_row_get(row, 'company_name')}** — "
                    f"{_row_get(row, 'location') or 'location unknown'}"
                ),
                "fields": [
                    {
                        "name": "First seen",
                        "value": _row_get(row, "first_seen") or "—",
                        "inline": True,
                    },
                    {
                        "name": "ATS",
                        "value": _row_get(row, "ats") or "—",
                        "inline": True,
                    },
                ],
            }
        ]
    }


def notify(webhook_configured: str, rows: Iterable) -> list[tuple[str, str, str]]:
    """Send Discord alerts for rows. Returns keys actually sent."""
    webhook = _resolve_webhook(webhook_configured)
    rows = list(rows)
    if not rows:
        return []
    if not webhook:
        log.info("notify: no webhook configured; skipping %d job(s)", len(rows))
        return []

    batch = rows[:MAX_BURST]
    sent: list[tuple[str, str, str]] = []
    for i, row in enumerate(batch):
        payload = _embed_for(row)
        try:
            http.post_json(webhook, payload, context="discord webhook")
            sent.append(
                (
                    _row_get(row, "ats"),
                    _row_get(row, "company"),
                    _row_get(row, "job_id"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("notify: post failed for %s: %s", _row_get(row, "title"), exc)
            continue
        if i < len(batch) - 1:
            time.sleep(SLEEP_BETWEEN)
    if len(rows) > MAX_BURST:
        log.info(
            "notify: capped at %d; %d remaining will send next cycle",
            MAX_BURST,
            len(rows) - MAX_BURST,
        )
    return sent
