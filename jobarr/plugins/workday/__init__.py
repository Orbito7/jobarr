"""Workday ATS fetcher.

Public Workday career sites are JS apps backed by an internal JSON API:

    POST https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
    {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}

We paginate the listing endpoint by 20 until we've collected `total`. The
listing does NOT carry job descriptions — those are fetched lazily by the
job_text (the export command and the job-text code).
"""

from __future__ import annotations

import json
import re
import time

from jobarr.plugin_api import HttpError, Job, PartialFetch, get_json, post_json, strip_html

PAGE_LIMIT = 20
MAX_PAGES = 50
REQUEST_TIMEOUT = 20
PAGE_SLEEP = 0.5


# https://<tenant>.<wd>.myworkdayjobs.com/[<locale>/]<site>[/...]
_LINK = re.compile(
    r"^https://(?P<tenant>[A-Za-z0-9-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com"
    r"/(?:[a-z]{2}-[A-Za-z]{2}/)?"
    # `wday` is the API path and a bare locale is no site: neither names a career site
    r"(?!(?i:wday)(?:[/?#]|$))(?![a-z]{2}-[A-Za-z]{2}(?:[/?#]|$))(?P<site>[A-Za-z0-9_-]+)"
)


def detect(url: str):
    m = _LINK.match(url) if isinstance(url, str) else None
    if not m:
        return None
    tenant = m["tenant"]
    return {"key": tenant, "name": tenant, "tenant": tenant, "wd": m["wd"], "site": m["site"]}


def _urls(company: dict) -> tuple[str, str, str]:
    """Return (jobs_api_url, cxs_base_url, public_site_url) for a company."""
    tenant = company["tenant"]
    wd = company["wd"]
    site = company["site"]
    host = f"https://{tenant}.{wd}.myworkdayjobs.com"
    jobs_api = f"{host}/wday/cxs/{tenant}/{site}/jobs"
    cxs_base = f"{host}/wday/cxs/{tenant}/{site}"
    public = f"{host}/{site}"
    return jobs_api, cxs_base, public


def _make_page_fetcher(company: dict):
    """Build the default page fetcher: POST the jobs API, one page per payload.

    On any 4xx, retry ONCE with a Referer header of the site's public URL
    before giving up (some tenants reject requests without it).
    """
    tenant = company["tenant"]
    jobs_api, _cxs_base, public = _urls(company)

    def fetch_page(payload: dict) -> dict:
        try:
            try:
                data = post_json(jobs_api, payload, timeout=REQUEST_TIMEOUT)
            except HttpError as e:
                if not 400 <= e.status < 500:
                    raise
                data = post_json(jobs_api, payload, timeout=REQUEST_TIMEOUT,
                                 headers={"Referer": public})
        except HttpError as e:
            raise RuntimeError(
                f"workday/{tenant}: HTTP {e.status} fetching {jobs_api}"
            ) from None
        if not isinstance(data, dict):
            raise RuntimeError(f"workday/{tenant}: empty reply from {jobs_api}")
        return data

    return fetch_page


def fetch(company: dict, page_fetcher=None, sleep=time.sleep) -> list[Job]:
    """Fetch all postings for a Workday board.

    `page_fetcher(payload) -> dict` is injectable for tests; the default posts
    to the live API with a one-shot Referer retry. `sleep` is likewise
    injectable so tests don't wait. A target with `first_page_only` set (the discover
    check) asks for one page and takes it as it is, with no partial-fetch error.
    """
    if page_fetcher is None:
        page_fetcher = _make_page_fetcher(company)
    search_text = company.get("search_text") or ""

    postings: list[dict] = []
    total: int | None = None
    first_only = bool(company.get("first_page_only"))
    for page_num in range(1 if first_only else MAX_PAGES):
        if page_num > 0:
            sleep(PAGE_SLEEP)
        offset = page_num * PAGE_LIMIT
        payload = {
            "appliedFacets": {},
            "limit": PAGE_LIMIT,
            "offset": offset,
            "searchText": search_text,
        }
        data = page_fetcher(payload)
        if total is None:
            total = int(data.get("total") or 0)
        page = data.get("jobPostings") or []
        if not page:
            break
        postings.extend(page)
        if total and len(postings) >= total:
            break
    jobs = parse(postings, company)
    if total and len(postings) < total and not first_only:
        # an empty page mid-run or the MAX_PAGES cap: the list is incomplete
        raise PartialFetch(
            jobs, f"workday/{company['tenant']}: got {len(postings)} of {total} postings"
        )
    return jobs


def parse(postings, company: dict) -> list[Job]:
    tenant = company["tenant"]
    name = company.get("name") or tenant
    _jobs_api, _cxs_base, public = _urls(company)

    jobs: list[Job] = []
    for p in postings or []:
        if not isinstance(p, dict):
            continue
        external_path = p.get("externalPath") or ""
        bullets = p.get("bulletFields") or []
        if bullets and bullets[0]:
            job_id = str(bullets[0])
        else:
            job_id = external_path
        url = f"{public}{external_path}" if external_path else public
        jobs.append(
            Job(
                ats="workday",
                company=tenant,
                company_name=name,
                job_id=job_id,
                title=p.get("title") or "",
                location=p.get("locationsText") or "",
                url=url,
                posted_at="",  # `postedOn` is relative text, not a date — never parse it
                raw=json.dumps(p),
            )
        )
    return jobs


def fetch_description(company: dict, external_path: str) -> str:
    """Fetch and plain-text-strip a single posting's description."""
    tenant = company["tenant"]
    _jobs_api, cxs_base, public = _urls(company)
    url = f"{cxs_base}{external_path}"
    try:
        try:
            data = get_json(url, timeout=REQUEST_TIMEOUT)
        except HttpError as e:
            if not 400 <= e.status < 500:
                raise
            data = get_json(url, timeout=REQUEST_TIMEOUT, headers={"Referer": public})
    except HttpError as e:
        raise RuntimeError(f"workday/{tenant}: HTTP {e.status} fetching {url}") from None
    info = data.get("jobPostingInfo") or {}
    return strip_html(info.get("jobDescription") or "")


def job_text(job: dict, target: dict | None, *, offline: bool = False) -> str | None:
    raw = job.get("raw") or {}
    # an older run may have cached the description in raw
    cached = (raw.get("description") or "").strip()
    if cached:
        return cached
    path = raw.get("externalPath")
    if not path:
        return ""
    if offline:
        return None  # not fetched yet
    if not target or not all(target.get(k) for k in ("tenant", "wd", "site")):
        return ""
    return fetch_description(target, path)


class WorkdayPlugin:
    api = 2
    key = "workday"
    label = "Workday"
    detect = staticmethod(detect)
    fetch = staticmethod(fetch)
    job_text = staticmethod(job_text)


PLUGIN = WorkdayPlugin()
