"""Parse fetcher fixtures — no network access."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobarr.plugins import ashby, greenhouse, lever, simplify


FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str):
    with open(FIXTURES / name) as f:
        return json.load(f)


def test_greenhouse_parse():
    data = _load("greenhouse_stripe.json")
    jobs = greenhouse.parse(data, "stripe", "Stripe")
    assert len(jobs) == len(data["jobs"])
    assert jobs, "expected at least one job in fixture"
    j = jobs[0]
    assert j.ats == "greenhouse"
    assert j.company == "stripe"
    assert j.company_name == "Stripe"
    assert isinstance(j.job_id, str) and j.job_id
    assert j.title
    assert j.url.startswith("http")
    # raw is valid json
    json.loads(j.raw)


def test_lever_parse():
    data = _load("lever_palantir.json")
    jobs = lever.parse(data, "palantir", "Palantir")
    assert jobs, "expected at least one job"
    j = jobs[0]
    assert j.ats == "lever"
    assert j.company == "palantir"
    assert isinstance(j.job_id, str) and j.job_id
    assert j.url.startswith("http")
    # posted_at either empty or ISO date
    if j.posted_at:
        assert len(j.posted_at) == 10


def test_ashby_parse():
    data = _load("ashby_ramp.json")
    jobs = ashby.parse(data, "ramp", "Ramp")
    assert jobs, "expected at least one job"
    j = jobs[0]
    assert j.ats == "ashby"
    assert j.company == "ramp"
    assert isinstance(j.job_id, str) and j.job_id
    assert j.url.startswith("http")


def test_simplify_parse_skips_inactive():
    data = _load("simplify_listings.json")
    all_items = data
    active_count = sum(1 for x in all_items if x.get("active"))
    jobs = simplify.parse(data)
    assert len(jobs) == active_count
    assert all(j.ats == "simplify" for j in jobs)
    # locations are joined with "; "
    for j in jobs:
        assert isinstance(j.location, str)
        assert isinstance(j.company, str) and j.company == j.company.lower()


def test_greenhouse_wrong_shape_raises():
    with pytest.raises(ValueError, match="greenhouse/stripe"):
        greenhouse.parse({"error": "maintenance"}, "stripe", "Stripe")
    with pytest.raises(ValueError, match="greenhouse/stripe"):
        greenhouse.parse(["not", "a", "dict"], "stripe", "Stripe")


def test_greenhouse_empty_board_is_not_an_error():
    assert greenhouse.parse({"jobs": []}, "stripe", "Stripe") == []


def test_ashby_wrong_shape_raises():
    with pytest.raises(ValueError, match="ashby/ramp"):
        ashby.parse({"message": "down"}, "ramp", "Ramp")


def test_lever_wrong_shape_raises():
    with pytest.raises(ValueError, match="lever/palantir"):
        lever.parse({"ok": False, "error": "Document not found"}, "palantir", "Palantir")


def test_lever_empty_board_is_not_an_error():
    assert lever.parse([], "palantir", "Palantir") == []
