"""Workday fetcher: parse against a saved page-1 fixture + pagination unit test.

No network access. The pagination test injects a fake page fetcher.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobarr.plugins import workday
from jobarr.html_text import strip_html
from jobarr.plugin_api import PartialFetch


FIXTURES = Path(__file__).parent / "fixtures"

# A company dict shaped like what the registry hands the fetcher.
NVIDIA = {
    "ats": "workday",
    "name": "NVIDIA",
    "tenant": "nvidia",
    "wd": "wd5",
    "site": "NVIDIAExternalCareerSite",
    "search_text": "intern",
}


def _load(name: str):
    with open(FIXTURES / name) as f:
        return json.load(f)


def test_parse_fixture():
    data = _load("workday_page1.json")
    jobs = workday.parse(data["jobPostings"], NVIDIA)
    assert len(jobs) == len(data["jobPostings"])
    assert jobs, "expected at least one posting in fixture"
    j = jobs[0]
    assert j.ats == "workday"
    assert j.company == "nvidia"          # derived from tenant
    assert j.company_name == "NVIDIA"
    assert isinstance(j.job_id, str) and j.job_id
    assert j.title
    assert j.posted_at == ""              # never parse "Posted X Days Ago"
    # url = public site + externalPath
    assert j.url.startswith(
        "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/"
    )
    posting = json.loads(j.raw)
    assert posting["externalPath"] in j.url
    # raw is the original posting object
    assert posting["title"] == j.title


def test_job_id_from_bullet_fields():
    postings = [
        {
            "title": "SWE Intern",
            "externalPath": "/job/Toronto/Software-Engineer-Intern_JR1234",
            "locationsText": "Toronto, Canada",
            "postedOn": "Posted 3 Days Ago",
            "bulletFields": ["JR1234"],
        }
    ]
    jobs = workday.parse(postings, NVIDIA)
    assert jobs[0].job_id == "JR1234"


def test_job_id_falls_back_to_external_path():
    postings = [
        {
            "title": "SWE Intern",
            "externalPath": "/job/Toronto/Software-Engineer-Intern_JR1234",
            "locationsText": "Toronto, Canada",
            "bulletFields": [],          # empty → fall back to externalPath
        }
    ]
    jobs = workday.parse(postings, NVIDIA)
    assert jobs[0].job_id == "/job/Toronto/Software-Engineer-Intern_JR1234"


def test_url_construction_and_empty_location():
    postings = [
        {
            "title": "SWE Intern",
            "externalPath": "/job/Remote/Intern_JR9",
            # locationsText missing entirely
            "bulletFields": ["JR9"],
        }
    ]
    jobs = workday.parse(postings, NVIDIA)
    j = jobs[0]
    assert j.location == ""
    assert j.url == (
        "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
        "/job/Remote/Intern_JR9"
    )


def test_pagination_requests_offsets_and_concatenates():
    """Two fake pages: assert offsets 0 then 20 requested, results concatenated."""
    pages = [
        {
            "total": 40,
            "jobPostings": [
                {"title": f"Job {i}", "externalPath": f"/p{i}", "bulletFields": [f"JR{i}"]}
                for i in range(20)
            ],
        },
        {
            "total": 40,
            "jobPostings": [
                {"title": f"Job {i}", "externalPath": f"/p{i}", "bulletFields": [f"JR{i}"]}
                for i in range(20, 40)
            ],
        },
    ]
    requested_offsets = []

    def fake_page_fetcher(payload):
        requested_offsets.append(payload["offset"])
        assert payload["searchText"] == "intern"  # config threaded through
        return pages[len(requested_offsets) - 1]

    jobs = workday.fetch(NVIDIA, page_fetcher=fake_page_fetcher, sleep=lambda _s: None)

    assert requested_offsets == [0, 20]
    assert len(jobs) == 40
    assert jobs[0].job_id == "JR0"
    assert jobs[-1].job_id == "JR39"


def test_pagination_stops_on_empty_page():
    pages = [
        {"total": 999, "jobPostings": [{"title": "A", "externalPath": "/a", "bulletFields": ["JRA"]}]},
        {"total": 999, "jobPostings": []},  # empty page halts the loop
    ]
    calls = []

    def fake(payload):
        calls.append(payload["offset"])
        return pages[len(calls) - 1]

    with pytest.raises(PartialFetch) as info:
        workday.fetch(NVIDIA, page_fetcher=fake, sleep=lambda _s: None)
    assert calls == [0, 20]
    assert len(info.value.jobs) == 1          # what came back is kept
    assert "got 1 of 999" in str(info.value)


def test_hitting_the_page_cap_is_a_partial_fetch(monkeypatch):
    monkeypatch.setattr(workday, "MAX_PAGES", 2)

    def fake(payload):
        start = payload["offset"]
        return {
            "total": 100,
            "jobPostings": [
                {"title": f"Job {i}", "externalPath": f"/p{i}", "bulletFields": [f"JR{i}"]}
                for i in range(start, start + 20)
            ],
        }

    with pytest.raises(PartialFetch) as info:
        workday.fetch(NVIDIA, page_fetcher=fake, sleep=lambda _s: None)
    assert len(info.value.jobs) == 40
    assert "got 40 of 100" in str(info.value)


def test_empty_board_is_not_a_partial_fetch():
    jobs = workday.fetch(NVIDIA, page_fetcher=lambda payload: {"total": 0, "jobPostings": []},
                         sleep=lambda _s: None)
    assert jobs == []


def test_strip_html():
    html = "<p>Hello <b>world</b></p><ul><li>a</li><li>b</li></ul>"
    text = strip_html(html)
    assert "Hello" in text and "world" in text
    assert "<" not in text and ">" not in text
    assert "a" in text and "b" in text


def test_page_fetch_retries_once_with_a_referer_on_a_4xx(monkeypatch):
    from jobarr import http  # noqa: F401
    calls = []

    def fake(url, payload, **kw):
        calls.append(kw.get("headers"))
        if len(calls) == 1:
            raise workday.HttpError(403, url)
        return {"total": 0, "jobPostings": []}

    monkeypatch.setattr(workday, "post_json", fake)
    assert workday.fetch(NVIDIA) == []
    assert calls[0] is None and "Referer" in calls[1]


def test_page_fetch_keeps_the_workday_wording_on_a_second_failure(monkeypatch):
    from jobarr import http  # noqa: F401

    def fake(url, payload, **kw):
        raise workday.HttpError(500 if kw.get("headers") else 403, url)

    monkeypatch.setattr(workday, "post_json", fake)
    with pytest.raises(RuntimeError, match=r"^workday/nvidia: HTTP 500 fetching "):
        workday.fetch(NVIDIA)


@pytest.mark.parametrize("url,site", [
    ("https://td.wd3.myworkdayjobs.com/TD_Bank_Careers", "TD_Bank_Careers"),
    ("https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers/job/x", "TD_Bank_Careers"),
])
def test_detect_finds_the_site(url, site):
    assert workday.detect(url) == {"key": "td", "name": "td", "tenant": "td", "wd": "wd3", "site": site}


@pytest.mark.parametrize("url", [
    "https://td.wd3.myworkdayjobs.com/wday/cxs/td/Site/jobs",
    "https://td.wd3.myworkdayjobs.com/wday",
    "https://td.wd3.myworkdayjobs.com/en-US",
    "https://td.wd3.myworkdayjobs.com/en-US/",
    "https://td.wd3.myworkdayjobs.com/en-US?x=1",
    "https://td.wd3.myworkdayjobs.com/en-US/wday/cxs/td/Site/jobs",
    "https://td.wd3.myworkdayjobs.com/",
    "https://example.com/Site",
])
def test_detect_gives_none_when_no_site_follows(url):
    assert workday.detect(url) is None


def test_first_page_only_asks_for_one_page_and_is_not_partial():
    offsets = []

    def fake(payload):
        offsets.append(payload["offset"])
        return {"total": 400, "jobPostings": [
            {"title": "t", "externalPath": f"/p{i}", "bulletFields": [f"JR{i}"]} for i in range(20)]}

    jobs = workday.fetch({**NVIDIA, "first_page_only": True}, page_fetcher=fake, sleep=lambda _s: None)
    assert offsets == [0] and len(jobs) == 20


@pytest.mark.parametrize("reply", [None, [], "x"])
def test_an_empty_reply_is_a_clear_error(monkeypatch, reply):
    monkeypatch.setattr(workday, "post_json", lambda url, payload, **kw: reply)
    with pytest.raises(RuntimeError, match=r"^workday/nvidia: empty reply from "):
        workday.fetch(NVIDIA)
