"""Lever built-in plug-in."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone

from jobarr.plugin_api import Job, get_json, strip_html

API = "https://api.lever.co/v0/postings/{slug}?mode=json"

_SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]*"
_PATTERNS = [
    re.compile(rf"jobs(?:\.eu)?\.lever\.co/({_SLUG})"),
    re.compile(rf"api\.lever\.co/v0/postings/({_SLUG})"),
]
_STOP_SLUGS = {"embed", "job_app", "jobs", "api"}


def detect(url: str):
    if not isinstance(url, str):
        return None
    for pattern in _PATTERNS:
        for m in pattern.finditer(url):
            slug = m.group(1)
            if slug.lower() not in _STOP_SLUGS:
                return {"key": slug, "name": slug, "slug": slug}
    return None


def fetch(target: dict) -> list[Job]:
    slug = target["slug"]
    data = get_json(API.format(slug=slug), context=f"lever/{slug}")
    return parse(data, slug, target.get("name") or slug)


def _epoch_ms_to_iso_date(v) -> str:
    if not isinstance(v, (int, float)) or v <= 0:
        return ""
    try:
        return (
            datetime.fromtimestamp(v / 1000.0, tz=timezone.utc)
            .date()
            .isoformat()
        )
    except (OSError, OverflowError, ValueError):
        return ""


def parse(data: list, company_slug: str, company_name: str) -> list[Job]:
    jobs: list[Job] = []
    if not isinstance(data, list):
        raise ValueError(f"lever/{company_slug}: unexpected response shape")
    for item in data:
        categories = item.get("categories") or {}
        jobs.append(
            Job(
                ats="lever",
                company=company_slug,
                company_name=company_name,
                job_id=str(item.get("id", "")),
                title=item.get("text") or "",
                location=(categories.get("location") or "") if isinstance(categories, dict) else "",
                url=item.get("hostedUrl") or item.get("applyUrl") or "",
                posted_at=_epoch_ms_to_iso_date(item.get("createdAt")),
                raw=json.dumps(item),
            )
        )
    return jobs


def job_text(job: dict, target: dict | None, *, offline: bool = False) -> str | None:
    raw = job.get("raw") or {}
    text = (raw.get("descriptionPlain") or "").strip()
    if not text:
        text = strip_html(html.unescape(raw.get("description") or "")).strip()
    return text


class LeverPlugin:
    api = 2
    key = "lever"
    label = "Lever"
    detect = staticmethod(detect)
    fetch = staticmethod(fetch)
    job_text = staticmethod(job_text)


PLUGIN = LeverPlugin()
