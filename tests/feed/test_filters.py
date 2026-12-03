"""Filter behavior tests. Use plain dicts as rows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from jobarr.feed.filters import FilterConfigError, Filters, apply, load_filters


def row(**kwargs):
    base = {
        "ats": "greenhouse",
        "company": "stripe",
        "company_name": "Stripe",
        "job_id": "1",
        "title": "Software Engineer",
        "location": "Toronto, ON",
        "url": "http://x",
        "posted_at": "2026-01-01",
        "first_seen": datetime.now(timezone.utc).isoformat(),
        "last_seen": datetime.now(timezone.utc).isoformat(),
        "status": "active",
        "notified": 0,
    }
    base.update(kwargs)
    return base


def test_empty_filters_show_everything_active():
    rows = [row(title="A"), row(title="B")]
    result = apply(rows, Filters())
    assert len(result) == 2


def test_status_filter_excludes_closed():
    rows = [row(title="A", status="active"), row(title="B", status="closed")]
    assert len(apply(rows, Filters(status="active"))) == 1
    assert len(apply(rows, Filters(status="closed"))) == 1
    assert len(apply(rows, Filters(status="all"))) == 2


def test_include_title():
    rows = [
        row(title="Software Engineering Intern"),
        row(title="Staff Engineer"),
    ]
    f = Filters(include_title=["intern"])
    result = apply(rows, f)
    assert len(result) == 1
    assert "Intern" in result[0]["title"]


def test_exclude_title():
    rows = [row(title="Intern"), row(title="Unpaid Intern")]
    f = Filters(exclude_title=["unpaid"])
    result = apply(rows, f)
    assert len(result) == 1
    assert result[0]["title"] == "Intern"


def test_include_location():
    rows = [row(location="Toronto, ON"), row(location="New York, NY")]
    result = apply(rows, Filters(include_location=["toronto"]))
    assert len(result) == 1


def test_include_company_matches_slug_or_name():
    rows = [row(company="stripe", company_name="Stripe"), row(company="anthropic", company_name="Anthropic")]
    result = apply(rows, Filters(include_company=["stripe"]))
    assert len(result) == 1
    result_by_name = apply(rows, Filters(include_company=["Anthropic"]))
    assert len(result_by_name) == 1


def test_posted_within_days():
    recent = row(first_seen=datetime.now(timezone.utc).isoformat())
    old = row(
        first_seen=(datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    )
    result = apply([recent, old], Filters(posted_within_days=7))
    assert len(result) == 1


def test_bad_regex_falls_back_to_substring():
    rows = [row(title="C++ Intern"), row(title="Swift Intern")]
    # `C++` is a bad regex (unbalanced `+`); should substring-match "C++".
    result = apply(rows, Filters(include_title=["C++"]))
    assert len(result) == 1
    assert result[0]["title"] == "C++ Intern"


def test_regex_matches_case_insensitive():
    rows = [row(title="New Grad SWE"), row(title="Senior SWE")]
    result = apply(rows, Filters(include_title=[r"new\s+grad"]))
    assert len(result) == 1


# --- load_filters --------------------------------------------------------

def _write(tmp_path, text):
    p = tmp_path / "filters.yml"
    p.write_text(text, encoding="utf-8")
    return p


def test_missing_file_means_no_filters(tmp_path):
    assert load_filters(tmp_path / "nope.yml") == Filters()


def test_empty_file_means_no_filters(tmp_path):
    assert load_filters(_write(tmp_path, "# only a comment\n")) == Filters()


def test_lists_load_as_before(tmp_path):
    f = load_filters(_write(tmp_path, (
        "include_title:\n  - intern\n  - co-op\n"
        "exclude_location: []\n"
        "include_company:\n"          # a key with no value = empty list
        "posted_within_days: 14\n"
        "status: all\n"
    )))
    assert f.include_title == ["intern", "co-op"]
    assert f.exclude_location == [] and f.include_company == []
    assert f.posted_within_days == 14 and f.status == "all"


def test_a_plain_string_is_a_one_item_list(tmp_path):
    f = load_filters(_write(tmp_path, "include_location: canada\n"))
    assert f.include_location == ["canada"]
    rows = [row(location="Toronto, Canada"), row(location="Austin, TX")]
    assert len(apply(rows, f)) == 1          # the filter is ON, not match-everything


def test_a_blank_string_is_an_empty_list(tmp_path):
    assert load_filters(_write(tmp_path, 'include_location: ""\n')).include_location == []


def test_numbers_inside_a_list_become_text(tmp_path):
    assert load_filters(_write(tmp_path, "include_title:\n  - 2027\n")).include_title == ["2027"]


@pytest.mark.parametrize("text, needle", [
    ("include_locations:\n  - canada\n", "include_locations"),            # misspelled key
    ("include_location:\n  canada: true\n", "include_location"),          # a mapping
    ("include_location: 5\n", "include_location"),                        # a number
    ("include_title:\n  - [intern, co-op]\n", "include_title"),           # a list inside the list
    ("posted_within_days: 7d\n", "posted_within_days"),
    ("posted_within_days: -1\n", "posted_within_days"),
    ("posted_within_days: true\n", "posted_within_days"),
    ("status: open\n", "status"),
    ("- intern\n- co-op\n", "key: value"),                                # top level is a list
    ("include_title: [intern\n", "not valid YAML"),
])
def test_bad_files_are_refused_with_the_key_named(tmp_path, text, needle):
    path = _write(tmp_path, text)
    with pytest.raises(FilterConfigError) as info:
        load_filters(path)
    assert needle in str(info.value)
    assert str(path) in str(info.value)


def test_filter_config_error_is_a_value_error():
    assert issubclass(FilterConfigError, ValueError)


def test_the_repo_default_file_loads():
    from pathlib import Path

    f = load_filters(Path(__file__).resolve().parents[2] / "feed" / "config" / "filters.yml")
    assert "intern" in f.include_title and "new grad" in f.include_title
    assert f.status == "active"


# --- poll refuses a bad file before fetching anything ---------------------

def test_poll_with_a_bad_filters_file_fetches_and_posts_nothing(tmp_path, monkeypatch, capsys):
    from jobarr.feed import __main__ as cli

    (tmp_path / "settings.yml").write_text(f"db_path: {tmp_path / 't.db'}\n", encoding="utf-8")
    (tmp_path / "companies.yml").write_text("companies: []\n", encoding="utf-8")
    bad = _write(tmp_path, "include_locations:\n  - canada\n")
    monkeypatch.delenv("JOBWATCH_WEBHOOK", raising=False)
    touched = []
    monkeypatch.setattr(cli.poller, "poll_all", lambda *a, **k: touched.append("poll") or [])
    monkeypatch.setattr(cli.notify, "notify", lambda *a, **k: touched.append("notify") or [])
    code = cli.main([
        "--settings", str(tmp_path / "settings.yml"),
        "--companies", str(tmp_path / "companies.yml"),
        "--filters", str(bad),
        "poll",
    ])
    assert code == 2
    assert touched == []
    assert "include_locations" in capsys.readouterr().err
