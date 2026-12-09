"""The free-text application questions of a job (Greenhouse, Ashby, Lever), fetched from each
board's public form data and cut down to the ones Claude may answer from the resume, profile
and posting. Best effort: any failure gives [] (a tailoring run never fails over this).
Stdlib only: the worker imports it."""

from __future__ import annotations

import html
import json
import re
import sys
from typing import Callable, Optional

from . import http

TIMEOUT_S = 10
SUPPORTED = ("greenhouse", "ashby", "lever")  # boards whose form questions can be fetched
MAX_QUESTIONS = 12
MAX_LABEL = 600

ASHBY_QUERY = (
    "query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { "
    "jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, "
    "jobPostingId: $jobPostingId) { id applicationForm { sections { title fieldEntries { "
    "... on FormFieldEntry { field isRequired } } } } } }")
_LEVER_CARD = re.compile(r'<input type="hidden" value="(\{&quot;[^"]*)" name="cards\[', re.S)

# Questions only the user can answer, or that a profile field already covers. Matched on the
# lowercased label; anything else long-form is left to Claude, who may mark it needs_user.
_DENY = re.compile(r"""\b(
    salary|compensation|pay\s+expectation|expected\s+(pay|rate|base)|desired\s+(pay|rate|salary)|
    deadline|other\s+(offers?|opportunit\w*|compan\w*|interviews?|processes)|competing|
    referr\w*|referred|do\s+you\s+know\s+(anyone|someone|any\s+(one|current|employee))|know\s+anyone|
    consent|privacy|gdpr|agree|acknowledg\w*|certify|attest|i\s+understand|
    visa|sponsor\w*|work\s+authori\w*|authori[sz]ed\s+to\s+work|citizen\w*|
    gender|pronouns?|race|ethnic\w*|veteran|disabilit\w*|sexual|
    linkedin|github|twitter|portfolio|website|url|
    cover\s+letter|r[ée]sum[ée]|\bcv\b|
    full\s+name|legal\s+name|preferred\s+name|first\s+name|last\s+name|email|phone|address|
    city|location|relocat\w*|time\s*zone|
    school|university|gpa|degree|major|graduat\w*|years\s+of|
    how\s+did\s+you\s+(hear|find|learn)|where\s+did\s+you\s+(hear|find)|
    criminal|background\s+check|non-?compete|security\s+clearance|
    anything\s+else|additional\s+information
)\b""", re.I | re.X)
# Availability and start-date questions: allowed only when the profile has a start date (the
# answer then comes from profile facts alone, see workflow/prompts/answers.md).
_AVAIL = re.compile(r"\b(availab\w*|start\s+date|earliest|notice\s+period|when\s+can\s+you)\b",
                    re.I)
# A plain text input is long-form only when its label is a real question.
_LONG_TEXT_INPUT = 80


def _label(text: object) -> str:
    text = html.unescape(str(text or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).replace("✱", "").strip()


def denied(label: str, availability: bool = False) -> bool:
    """Questions Claude must not answer. `availability`: the profile has a start date, so an
    availability or start-date question is let through (offers, deadlines, salary, consent, EEO
    and referrals stay denied either way)."""
    if _DENY.search(label):
        return True
    return not availability and bool(_AVAIL.search(label))


def keep(label: str, kind: str, availability: bool = False) -> bool:
    """Whether a form field is a free-text question for Claude. kind: textarea | text | other."""
    if not label or len(label) > MAX_LABEL or denied(label, availability):
        return False
    if kind == "textarea":
        return True
    if kind == "text" and availability and _AVAIL.search(label):
        return True  # a short availability input still takes a plain fact from the profile
    return kind == "text" and len(label) >= _LONG_TEXT_INPUT


def _greenhouse(board: str, job_id: str, get_json, avail: bool = False) -> list:
    d = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?questions=true",
                 timeout=TIMEOUT_S, context=f"greenhouse/{board} questions")
    out = []
    for q in (d.get("questions") if isinstance(d, dict) else None) or []:
        label = _label(q.get("label"))
        for f in q.get("fields") or []:
            t = f.get("type")
            if t in ("textarea", "input_text"):
                if keep(label, "textarea" if t == "textarea" else "text", avail):
                    out.append({"question": label})
                break
            if t in ("input_hidden", "input_file"):
                continue
            break
    return out


def _ashby(board: str, job_id: str, post_json, avail: bool = False) -> list:
    d = post_json("https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting",
                  {"operationName": "ApiJobPosting", "query": ASHBY_QUERY,
                   "variables": {"organizationHostedJobsPageName": board,
                                 "jobPostingId": job_id}},
                  timeout=TIMEOUT_S, context=f"ashby/{board} questions")
    posting = ((d or {}).get("data") or {}).get("jobPosting") if isinstance(d, dict) else None
    out = []
    for s in ((posting or {}).get("applicationForm") or {}).get("sections") or []:
        for e in s.get("fieldEntries") or []:
            f = e.get("field") or {}
            kind = {"LongText": "textarea", "String": "text"}.get(f.get("type"), "other")
            label = _label(f.get("title"))
            if keep(label, kind, avail):
                out.append({"question": label})
    return out


def _lever(board: str, job_id: str, get_text, avail: bool = False) -> list:
    page = None
    for host in ("jobs.lever.co", "jobs.eu.lever.co"):
        try:
            page = get_text(f"https://{host}/{board}/{job_id}/apply", timeout=TIMEOUT_S,
                            context=f"lever/{board} questions")
            break
        except http.HttpError as e:
            if e.status != 404:
                raise
    if not page:
        return []
    out = []
    for m in _LEVER_CARD.finditer(page):
        try:
            card = json.loads(html.unescape(m.group(1)))
        except ValueError:
            continue
        for f in card.get("fields") or []:
            kind = {"textarea": "textarea", "text": "text"}.get(f.get("type"), "other")
            label = _label(f.get("text"))
            if keep(label, kind, avail):
                out.append({"question": label})
    return out


def fetch(ats: str, board: str, job_id: str, *, get_json: Optional[Callable] = None,
          get_text: Optional[Callable] = None, post_json: Optional[Callable] = None,
          availability: bool = False) -> list:
    """[{"question": str}] for the job's free-text questions, in form order, deduplicated.
    `availability`: let availability and start-date questions through (the profile has a start date).
    [] for an unsupported source or on any error. The HTTP functions are injectable for tests."""
    if not (ats and board and job_id) or "/" in board or "/" in str(job_id):
        return []
    get_json = get_json or http.get_json
    get_text = get_text or http.get_text
    post_json = post_json or http.post_json
    try:
        if ats == "greenhouse":
            found = _greenhouse(board, str(job_id), get_json, availability)
        elif ats == "ashby":
            found = _ashby(board, str(job_id), post_json, availability)
        elif ats == "lever":
            found = _lever(board, str(job_id), get_text, availability)
        else:
            return []
    except Exception as e:  # noqa: BLE001 - best effort, never fail a run
        print(f"form questions {ats}/{board}/{job_id}: {e}", file=sys.stderr, flush=True)
        return []
    seen, out = set(), []
    for q in found:
        key = q["question"].lower()
        if key not in seen:
            seen.add(key)
            out.append(q)
    return out[:MAX_QUESTIONS]
