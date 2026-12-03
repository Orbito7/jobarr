"""Greenhouse built-in plug-in."""

from __future__ import annotations

import html
import json
import re

from jobarr.plugin_api import Job, get_json, strip_html

API = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"

# Each pattern's group 1 is the board slug: one path segment of url-safe characters.
_SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]*"
_PATTERNS = [
    # public board (and the EU board)
    re.compile(rf"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?!embed\b)({_SLUG})"),
    re.compile(rf"boards-api\.greenhouse\.io/v1/boards/({_SLUG})"),
    # embedded application widget: the slug is in the ?for= query parameter
    re.compile(rf"greenhouse\.io/embed/job_app\?(?:[^\"\s]*&)?for=({_SLUG})"),
]
# Path segments that look like a slug but never are (widget and route names).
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
    data = get_json(API.format(slug=slug), context=f"greenhouse/{slug}")
    return parse(data, slug, target.get("name") or slug)


def parse(data: dict, company_slug: str, company_name: str) -> list[Job]:
    jobs: list[Job] = []
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError(f"greenhouse/{company_slug}: unexpected response shape")
    for item in data.get("jobs", []):
        location = ""
        loc = item.get("location") or {}
        if isinstance(loc, dict):
            location = loc.get("name") or ""
        jobs.append(
            Job(
                ats="greenhouse",
                company=company_slug,
                company_name=company_name,
                job_id=str(item.get("id", "")),
                title=item.get("title") or "",
                location=location,
                url=item.get("absolute_url") or "",
                posted_at=(item.get("updated_at") or "")[:10]
                if item.get("updated_at")
                else "",
                raw=json.dumps(item),
            )
        )
    return jobs


def job_text(job: dict, target: dict | None, *, offline: bool = False) -> str | None:
    # Greenhouse stores `content` HTML-entity-escaped (`&lt;h2&gt;`): unescape once first.
    content = (job.get("raw") or {}).get("content") or ""
    return strip_html(html.unescape(content)).strip() if content else ""


class GreenhousePlugin:
    api = 2
    key = "greenhouse"
    label = "Greenhouse"
    detect = staticmethod(detect)
    fetch = staticmethod(fetch)
    job_text = staticmethod(job_text)


PLUGIN = GreenhousePlugin()
