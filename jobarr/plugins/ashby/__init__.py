"""Ashby built-in plug-in."""

from __future__ import annotations

import html
import json
import re

from jobarr.plugin_api import Job, get_json, strip_html

API = "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"

_SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]*"
_PATTERNS = [
    re.compile(rf"jobs\.ashbyhq\.com/({_SLUG})"),
    re.compile(rf"api\.ashbyhq\.com/posting-api/job-board/({_SLUG})"),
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
    data = get_json(API.format(slug=slug), context=f"ashby/{slug}")
    return parse(data, slug, target.get("name") or slug)


def parse(data: dict, company_slug: str, company_name: str) -> list[Job]:
    jobs: list[Job] = []
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError(f"ashby/{company_slug}: unexpected response shape")
    for item in data.get("jobs", []):
        location = item.get("location") or ""
        if isinstance(location, dict):
            location = location.get("name") or ""
        posted_at = ""
        if item.get("publishedAt"):
            posted_at = str(item["publishedAt"])[:10]
        jobs.append(
            Job(
                ats="ashby",
                company=company_slug,
                company_name=company_name,
                job_id=str(item.get("id", "")),
                title=item.get("title") or "",
                location=location if isinstance(location, str) else "",
                url=item.get("jobUrl") or item.get("applyUrl") or "",
                posted_at=posted_at,
                raw=json.dumps(item),
            )
        )
    return jobs


def job_text(job: dict, target: dict | None, *, offline: bool = False) -> str | None:
    raw = job.get("raw") or {}
    text = (raw.get("descriptionPlain") or "").strip()
    if not text:
        text = strip_html(html.unescape(raw.get("descriptionHtml") or "")).strip()
    return text


class AshbyPlugin:
    api = 2
    key = "ashby"
    label = "Ashby"
    detect = staticmethod(detect)
    fetch = staticmethod(fetch)
    job_text = staticmethod(job_text)


PLUGIN = AshbyPlugin()
