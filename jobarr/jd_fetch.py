"""Fetch a feed job's description from its link, and check it is the right posting.

A feed job (Simplify) carries no description. When Prepare finds none pasted or cached,
`jd.extract_jd` asks here:

1. A link on Greenhouse, Lever or Ashby (`feedlink.target_for`): the board's public list is
   fetched through its plug-in (`fetch`) and the posting's text comes from its `job_text`.
2. Any other link, or a board whose list does not hold the posting: the page is fetched with
   `jobarr.http`. A schema.org JobPosting in JSON-LD wins; otherwise the page's readable text.

The posting's company and title are then compared with the job row. A clear mismatch is
rejected, so another company's posting is never used. When unsure, the text is accepted.
Stdlib only. Nothing here raises: a failure is a Fetched with no text and a reason.
"""

from __future__ import annotations

import html
import ipaddress
import json
import logging
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Optional
from urllib.parse import urlparse

from . import feedlink, plugins
from .html_text import strip_html

log = logging.getLogger(__name__)

MAX_PAGE_BYTES = 2_000_000
MAX_TEXT_CHARS = 30_000
MIN_PAGE_CHARS = 200  # shorter readable text is a script shell or a login wall, not a posting
FETCH_TIMEOUT = 15


@dataclass
class Fetched:
    text: str = ""
    title: str = ""
    company: str = ""
    source: str = ""       # "board:<ats>", "json-ld" or "html"
    reason: str = ""       # why there is no text ("" when there is)


# ------------------------------------------------------------------ matching
_COMPANY_NOISE = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "the", "plc", "gmbh"}
_TITLE_GENERIC = {
    "intern", "internship", "interns", "summer", "fall", "winter", "spring", "the", "and", "of", "for",
    "new", "grad", "co", "op", "coop", "sr", "senior", "jr", "junior", "i", "ii", "iii", "remote",
    "us", "usa", "a", "in", "at", "to", "program", "student", "students",
}
_TITLE_ALIASES = {"swe": "software engineer", "sde": "software engineer", "mle": "machine learning engineer",
                  "eng": "engineer", "engineering": "engineer", "developer": "engineer"}


def _words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", html.unescape(value or "").lower())


def _company_key(value: str) -> str:
    return "".join(w for w in _words(value) if w not in _COMPANY_NOISE)


def companies_match(a: str, b: str) -> bool:
    """Whether two company names (or a board slug and a name) can be the same company. Unknown
    (empty) matches anything."""
    ka, kb = _company_key(a), _company_key(b)
    if not ka or not kb or ka == kb:
        return True
    short, long_ = sorted((ka, kb), key=len)
    if len(short) >= 3 and (short in long_ or long_.startswith(short)):
        return True
    return SequenceMatcher(None, ka, kb).ratio() >= 0.8


def _title_tokens(value: str) -> set[str]:
    out: set[str] = set()
    for w in _words(value):
        for part in _TITLE_ALIASES.get(w, w).split():
            if part not in _TITLE_GENERIC and not re.fullmatch(r"20\d\d", part):
                out.add(part)
    return out


def titles_match(a: str, b: str) -> bool:
    """False only for two titles that share no meaningful word and look different."""
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb or ta & tb:
        return True
    return SequenceMatcher(None, " ".join(_words(a)), " ".join(_words(b))).ratio() >= 0.5


def mismatch(row: Any, got: Fetched, *, page_text: str = "") -> Optional[str]:
    """A plain reason when `got` is clearly a different posting than `row`, else None."""
    company, title = row["company_name"], row["title"]
    differs = False
    if got.company and not companies_match(company, got.company):
        differs = True
    elif got.title and not titles_match(title, got.title):
        differs = True
    elif page_text and not got.company and not got.title:
        # a bare page names neither: reject only when it never mentions the company and
        # shares no title word
        ckey = _company_key(company)
        hay = "".join(_words(page_text))
        differs = bool(ckey) and ckey not in hay and not (_title_tokens(title) & set(_words(page_text)))
    if not differs:
        return None
    what = " at ".join(x for x in (got.title, got.company) if x) or "another posting"
    return f"The link points to a different posting ({what})"


# --------------------------------------------------------------------- pages
_LD_RE = re.compile(r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
                    re.I | re.S)
_NOISE_RE = re.compile(r"<(script|style|noscript|template|svg)\b.*?</\1\s*>", re.I | re.S)


def _walk_ld(node: Any):
    if isinstance(node, list):
        for item in node:
            yield from _walk_ld(item)
    elif isinstance(node, dict):
        yield node
        yield from _walk_ld(node.get("@graph"))


def _is_job_posting(node: dict) -> bool:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return "JobPosting" in kinds


def _org_name(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("name")
    elif isinstance(value, list) and value:
        return _org_name(value[0])
    return value.strip() if isinstance(value, str) else ""


def parse_json_ld(page: str) -> Optional[Fetched]:
    """The first schema.org JobPosting with a description in the page's JSON-LD, or None."""
    for m in _LD_RE.finditer(page):
        try:
            data = json.loads(html.unescape(m.group(1)).strip())
        except ValueError:
            try:
                data = json.loads(m.group(1).strip())
            except ValueError:
                continue
        for node in _walk_ld(data):
            if not _is_job_posting(node):
                continue
            desc = node.get("description")
            text = strip_html(html.unescape(desc)).strip() if isinstance(desc, str) else ""
            if text:
                title = node.get("title") or node.get("name") or ""
                return Fetched(text=text, title=title.strip() if isinstance(title, str) else "",
                               company=_org_name(node.get("hiringOrganization")), source="json-ld")
    return None


def page_text(page: str) -> str:
    """The readable text of an HTML page, without scripts and styles."""
    return strip_html(_NOISE_RE.sub(" ", page)).strip()


def _blocked_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return True
    return not ip.is_global


def _blocked_host(url: str) -> bool:
    """A link to this machine or a private network is never fetched. The host name is
    resolved, and every address it resolves to must be a public one."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return True
    host = (parsed.hostname or "").lower()
    if host in ("localhost", "") or host.endswith((".local", ".internal", ".lan", ".home.arpa")):
        return True
    try:
        ipaddress.ip_address(host)
        return _blocked_ip(host)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except (OSError, UnicodeError):
        return True
    return not infos or any(_blocked_ip(info[4][0]) for info in infos)


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """Every redirect hop is checked like the first link."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _blocked_host(newurl):
            raise urllib.error.URLError("redirect to a blocked address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_CheckedRedirect)


def _fetch_page(url: str) -> str:
    from .http import _headers, _decode  # the same user agent and decoding as other fetches
    req = urllib.request.Request(url, headers=_headers(None))
    with _OPENER.open(req, timeout=FETCH_TIMEOUT) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        body = resp.read(MAX_PAGE_BYTES + 1)
        charset = resp.headers.get_content_charset() or "utf-8"
    if len(body) > MAX_PAGE_BYTES:
        raise RuntimeError("page too large")
    return _decode(body, charset)


def fetch_url(row: Any, url: str) -> Fetched:
    if _blocked_host(url):
        return Fetched(reason="The link cannot be fetched")
    try:
        page = _fetch_page(url)
    except Exception as exc:  # noqa: BLE001 - a failed fetch means no text
        log.warning("jd fetch of %s failed: %s", urlparse(url).netloc, exc)
        return Fetched(reason="The posting could not be fetched")
    got = parse_json_ld(page)
    if got is not None:
        bad = mismatch(row, got)
        return Fetched(reason=bad) if bad else _capped(got)
    text = page_text(page)
    if len(text) < MIN_PAGE_CHARS:
        return Fetched(reason="The page has no readable description")
    got = Fetched(text=text, source="html")
    bad = mismatch(row, got, page_text=text)
    return Fetched(reason=bad) if bad else _capped(got)


def _capped(got: Fetched) -> Fetched:
    got.text = got.text[:MAX_TEXT_CHARS].strip()
    return got


def fetch_board(row: Any, target: dict) -> Fetched:
    """The posting's text through the board plug-in: its public list, then `job_text`."""
    loaded = plugins.current().get(target["ats"])
    fetch = getattr(loaded.plugin, "fetch", None) if loaded else None
    job_text = getattr(loaded.plugin, "job_text", None) if loaded else None
    if not callable(fetch) or not callable(job_text):
        return Fetched(reason="The board is not available")
    board = {"slug": target["company"], "name": target["company"], "key": target["company"]}
    try:
        for job in fetch(board):
            if str(job.job_id) != target["job_id"]:
                continue
            stored = plugins.stored_job(job.__dict__)
            text = job_text(stored, board, offline=False)
            text = text.strip() if isinstance(text, str) else ""
            if not text:
                break
            got = Fetched(text=text, title=job.title or "", company=target["company"],
                          source=f"board:{target['ats']}")
            bad = mismatch(row, got)
            return Fetched(reason=bad) if bad else _capped(got)
    except Exception as exc:  # noqa: BLE001
        log.warning("%s board fetch failed: %s", target["ats"], exc)
    return Fetched(reason="The board has no such posting")


def fetch_description(row: Any) -> Fetched:
    """The description behind a feed job's link, or a Fetched whose `reason` says why not."""
    url = ""
    try:
        url = (row["url"] or "").strip()
    except (KeyError, IndexError):
        pass
    if not url:
        return Fetched(reason="The job has no link")
    target = feedlink.target_for(url)
    if target is not None:
        got = fetch_board(row, target)
        if got.text or got.reason.startswith("The link points"):
            return got
    return fetch_url(row, url)
