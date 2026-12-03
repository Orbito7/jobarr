"""Board-slug extraction from url/raw text. Pure, no network."""

from __future__ import annotations

import pytest

from jobarr.feed import discover


@pytest.fixture(autouse=True)
def boards(builtins):
    return builtins.boards()


def test_extract_all_ats_hosts(boards):
    text = " ".join(
        [
            "https://job-boards.greenhouse.io/10alabs/jobs/4203095009",
            "https://boards.greenhouse.io/acme/jobs/1",
            "https://job-boards.eu.greenhouse.io/euco/jobs/2",
            "https://boards-api.greenhouse.io/v1/boards/apico/jobs",
            "https://jobs.lever.co/plaid/abc-123",
            "https://api.lever.co/v0/postings/voleon",
            "https://jobs.ashbyhq.com/1password/uuid/application",
        ]
    )
    found = set(discover.extract_from_text(text, boards))
    assert ("greenhouse", "10alabs") in found
    assert ("greenhouse", "acme") in found
    assert ("greenhouse", "euco") in found
    assert ("greenhouse", "apico") in found
    assert ("lever", "plaid") in found
    assert ("lever", "voleon") in found
    assert ("ashby", "1password") in found


def test_greenhouse_embed_widget_uses_for_param(boards):
    text = 'src="https://boards.greenhouse.io/embed/job_app?for=stripe&token=9"'
    found = set(discover.extract_from_text(text, boards))
    assert ("greenhouse", "stripe") in found
    # "embed" itself must never be mistaken for a slug
    assert ("greenhouse", "embed") not in found


def test_ignores_unrelated_hosts(boards):
    text = "https://jobs.smartrecruiters.com/Foo/1 https://example.com/x"
    assert discover.extract_from_text(text, boards) == {}


def test_scan_rows_dedupes_case_insensitively(boards):
    rows = [
        {"url": "https://jobs.lever.co/AIFund/1", "raw": ""},
        {"url": "https://jobs.lever.co/aifund/2", "raw": ""},
    ]
    scanned = discover.scan_rows(rows, boards)
    assert scanned == {("lever", "aifund"): {"key": "AIFund", "name": "AIFund", "slug": "AIFund"}}  # first-seen casing kept


def test_new_candidates_drops_registered_slugs(boards):
    rows = [
        {"url": "https://boards.greenhouse.io/stripe/jobs/1", "raw": ""},
        {"url": "https://jobs.ashbyhq.com/newco/x", "raw": ""},
    ]
    existing = {("greenhouse", "stripe")}
    out = discover.new_candidates(rows, existing, boards)
    assert out == [("ashby", "newco")]
