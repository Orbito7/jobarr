"""Simplify feed: loud failure, whole-feed closing, poll exit code. No network."""

from __future__ import annotations

import pytest

from jobarr.feed import __main__ as cli
from jobarr.feed import db, poller
from jobarr.feed.config import Settings
from jobarr.plugin_api import Job
from jobarr.plugins import simplify


def sjob(company: str, job_id: str, ats: str = "simplify") -> Job:
    return Job(
        ats=ats,
        company=company,
        company_name=company.title(),
        job_id=job_id,
        title="SWE Intern",
        location="Toronto",
        url="http://x",
        posted_at="",
        raw="{}",
    )


def _status(conn, ats, company, job_id):
    row = conn.execute(
        "SELECT status FROM jobs WHERE ats=? AND company=? AND job_id=?",
        (ats, company, job_id),
    ).fetchone()
    return row["status"] if row else None


LISTING = [{"active": True, "company_name": "Acme", "id": "1", "title": "Intern", "url": "http://x"}]


# --- the fetcher ---------------------------------------------------------

def test_fetch_raises_when_every_url_fails(monkeypatch):
    def boom(url, **kwargs):
        raise RuntimeError("HTTP 404")

    monkeypatch.setattr(simplify, "get_json", boom)
    with pytest.raises(RuntimeError, match="all 2 URLs failed"):
        simplify.fetch({"urls": ["http://a.invalid/1", "http://a.invalid/2"]})


def test_fetch_returns_the_first_url_that_answers(monkeypatch):
    calls = []

    def fake(url, **kwargs):
        calls.append(url)
        if url.endswith("/1"):
            raise RuntimeError("HTTP 404")
        return LISTING

    monkeypatch.setattr(simplify, "get_json", fake)
    jobs = simplify.fetch({"urls": ["http://a.invalid/1", "http://a.invalid/2", "http://a.invalid/3"]})
    assert calls == ["http://a.invalid/1", "http://a.invalid/2"]
    assert [j.company for j in jobs] == ["acme"]


def test_a_wrong_shaped_answer_counts_as_a_failed_url(monkeypatch):
    monkeypatch.setattr(simplify, "get_json", lambda url, **kwargs: {"message": "Not Found"})
    with pytest.raises(RuntimeError, match="all 1 URLs failed"):
        simplify.fetch({"urls": ["http://a.invalid/1"]})


def test_parse_rejects_a_non_list():
    with pytest.raises(ValueError, match="expected a JSON list"):
        simplify.parse({"message": "Not Found"})


# --- db.close_unseen -----------------------------------------------------

def test_close_unseen_closes_only_that_ats_and_takes_many_keys():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [sjob("oldco", "1"), sjob("keepco", "1"), sjob("keepco", "2"),
                          sjob("cohere", "1", ats="greenhouse")])
    seen = [("keepco", "1")] + [("bulk", str(i)) for i in range(40000)]
    assert db.close_unseen(conn, "simplify", seen) == 2
    assert _status(conn, "simplify", "oldco", "1") == "closed"
    assert _status(conn, "simplify", "keepco", "1") == "active"
    assert _status(conn, "simplify", "keepco", "2") == "closed"
    assert _status(conn, "greenhouse", "cohere", "1") == "active"


# --- the poller ----------------------------------------------------------

def _seeded():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [sjob("oldco", "1"), sjob("keepco", "1"), sjob("keepco", "2"),
                          sjob("cohere", "1", ats="greenhouse")])
    return conn


def test_poll_feed_closes_rows_that_left_the_feed(monkeypatch, builtins):
    conn = _seeded()
    monkeypatch.setattr(simplify.PLUGIN, "fetch",
                        lambda target: [sjob("keepco", "1"), sjob("newco", "9")])
    r = poller._poll_feed(conn, "simplify", Settings(), builtins)
    assert r.ok and r.count == 2 and r.inserted == 1 and r.closed == 2
    assert _status(conn, "simplify", "oldco", "1") == "closed"      # company gone from the feed
    assert _status(conn, "simplify", "keepco", "2") == "closed"     # posting gone, company still there
    assert _status(conn, "simplify", "keepco", "1") == "active"
    assert _status(conn, "simplify", "newco", "9") == "active"
    assert _status(conn, "greenhouse", "cohere", "1") == "active"   # other sources untouched


def test_poll_feed_failed_fetch_closes_nothing(monkeypatch, builtins):
    conn = _seeded()

    def boom(target):
        raise RuntimeError("simplify: all 2 URLs failed (last: HTTP 404)")

    monkeypatch.setattr(simplify.PLUGIN, "fetch", boom)
    r = poller._poll_feed(conn, "simplify", Settings(), builtins)
    assert not r.ok and "all 2 URLs failed" in r.error
    assert _status(conn, "simplify", "oldco", "1") == "active"
    assert _status(conn, "simplify", "keepco", "2") == "active"


def test_poll_feed_empty_listing_is_a_failure_and_closes_nothing(monkeypatch, builtins):
    conn = _seeded()
    monkeypatch.setattr(simplify.PLUGIN, "fetch", lambda target: [])
    r = poller._poll_feed(conn, "simplify", Settings(), builtins)
    assert not r.ok and "no listings" in r.error
    assert _status(conn, "simplify", "oldco", "1") == "active"
    assert _status(conn, "simplify", "keepco", "1") == "active"


# --- cmd_poll ------------------------------------------------------------

def _run_poll(tmp_path, monkeypatch, results, extra=()):
    """Run cmd_poll with a temp database, a fake poll_all and a fake notifier.
    Returns (exit code, database path, list of notify calls)."""
    db_path = tmp_path / "t.db"
    (tmp_path / "settings.yml").write_text(f"db_path: {db_path}\n", encoding="utf-8")
    (tmp_path / "companies.yml").write_text("companies: []\n", encoding="utf-8")
    monkeypatch.delenv("JOBWATCH_WEBHOOK", raising=False)
    monkeypatch.setattr(cli.poller, "poll_all", lambda *a, **k: results)
    calls = []

    def fake_notify(webhook, rows):
        calls.append(list(rows))
        return []

    monkeypatch.setattr(cli.notify, "notify", fake_notify)
    args = cli.build_parser().parse_args([
        "--settings", str(tmp_path / "settings.yml"),
        "--companies", str(tmp_path / "companies.yml"),
        "--filters", str(tmp_path / "missing-filters.yml"),
        "poll", *extra,
    ])
    return cli.cmd_poll(args), db_path, calls


def test_poll_exits_1_when_no_source_succeeded(tmp_path, monkeypatch):
    results = [poller.PollResult("greenhouse/a", ok=False, error="HTTP 500"),
               poller.PollResult("simplify", ok=False, error="all 2 URLs failed")]
    code, _, _ = _run_poll(tmp_path, monkeypatch, results)
    assert code == 1


def test_poll_exits_0_when_one_source_succeeded(tmp_path, monkeypatch):
    results = [poller.PollResult("greenhouse/a", ok=True, count=3),
               poller.PollResult("simplify", ok=False, error="all 2 URLs failed")]
    code, _, _ = _run_poll(tmp_path, monkeypatch, results)
    assert code == 0


def test_poll_exits_0_with_no_sources_configured(tmp_path, monkeypatch):
    code, _, _ = _run_poll(tmp_path, monkeypatch, [])
    assert code == 0


def test_poll_seed_marks_everything_announced_and_posts_nothing(tmp_path, monkeypatch):
    db_path = tmp_path / "t.db"
    conn = db.connect(str(db_path))
    db.upsert_jobs(conn, [sjob("acme", "1"), sjob("acme", "2")])
    conn.close()
    results = [poller.PollResult("simplify", ok=True, count=2)]
    code, _, calls = _run_poll(tmp_path, monkeypatch, results, extra=("--seed",))
    assert code == 0
    assert calls == []                      # the notifier was never called
    conn = db.connect(str(db_path))
    assert db.get_unnotified(conn) == []
