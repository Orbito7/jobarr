"""SimplifyJobs GitHub listings feed."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from jobarr.plugin_api import Job, get_json


DEFAULT_URLS = [
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
]

log = logging.getLogger(__name__)


def fetch(target: dict | None = None) -> list[Job]:
    """Return the listing from the first URL that answers (`target["urls"]`, else the default).

    The URLs are alternates for the SAME list (a fallback chain), not
    several lists to merge: a URL after one that works is never read.
    Raises when none of them returns a listing.
    """
    tried_urls = (target or {}).get("urls") or DEFAULT_URLS
    last_err = None
    for url in tried_urls:
        try:
            data = get_json(url, context=f"simplify:{url}")
            return parse(data)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            log.warning("simplify: %s failed (%s), trying next URL", url, exc)
            continue
    raise RuntimeError(f"simplify: all {len(tried_urls)} URLs failed (last: {last_err})")


def _epoch_to_iso_date(v) -> str:
    if not isinstance(v, (int, float)) or v <= 0:
        return ""
    try:
        return (
            datetime.fromtimestamp(float(v), tz=timezone.utc).date().isoformat()
        )
    except (OSError, OverflowError, ValueError):
        return ""


def parse(data) -> list[Job]:
    jobs: list[Job] = []
    if not isinstance(data, list):
        raise ValueError(f"simplify: expected a JSON list, got {type(data).__name__}")
    for item in data:
        if not isinstance(item, dict):
            continue
        if item.get("active") is False:
            continue
        company_name = item.get("company_name") or ""
        if not company_name:
            continue
        company_slug = company_name.lower().strip()
        locations = item.get("locations") or []
        if isinstance(locations, list):
            location = "; ".join(str(x) for x in locations if x)
        else:
            location = str(locations)
        jobs.append(
            Job(
                ats="simplify",
                company=company_slug,
                company_name=company_name,
                job_id=str(item.get("id", "")),
                title=item.get("title") or "",
                location=location,
                url=item.get("url") or "",
                posted_at=_epoch_to_iso_date(item.get("date_posted")),
                raw=json.dumps(item),
            )
        )
    return jobs


def job_text(job: dict, target: dict | None, *, offline: bool = False) -> str | None:
    return ""  # the listing carries no description


class SimplifyPlugin:
    api = 2
    key = "simplify"
    label = "Simplify"
    needs_target = False  # one feed of its own; each listing names its company
    default_urls = DEFAULT_URLS
    fetch = staticmethod(fetch)
    job_text = staticmethod(job_text)


PLUGIN = SimplifyPlugin()
