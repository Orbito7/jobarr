"""Database contract tests — use :memory: for isolation."""

from __future__ import annotations

from jobarr.feed import db
from jobarr.feed.models import Job


def make_job(job_id="1", title="SWE Intern", location="Toronto", url="http://x"):
    return Job(
        ats="greenhouse",
        company="cohere",
        company_name="Cohere",
        job_id=job_id,
        title=title,
        location=location,
        url=url,
        posted_at="2026-01-01",
        raw="{}",
    )


def _get_row(conn, ats, company, job_id):
    cur = conn.execute(
        "SELECT * FROM jobs WHERE ats=? AND company=? AND job_id=?",
        (ats, company, job_id),
    )
    return cur.fetchone()


def test_upsert_inserts_new_row():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [make_job()])
    row = _get_row(conn, "greenhouse", "cohere", "1")
    assert row is not None
    assert row["status"] == "active"
    assert row["notified"] == 0
    assert row["first_seen"] == row["last_seen"]


def test_upsert_twice_preserves_first_seen_and_notified():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [make_job()])
    first = _get_row(conn, "greenhouse", "cohere", "1")
    # Simulate a prior notification.
    db.mark_notified(conn, [("greenhouse", "cohere", "1")])
    # Upsert same job with a new title.
    db.upsert_jobs(conn, [make_job(title="Senior SWE Intern")])
    second = _get_row(conn, "greenhouse", "cohere", "1")
    assert second["first_seen"] == first["first_seen"]
    assert second["title"] == "Senior SWE Intern"
    assert second["notified"] == 1


def test_mark_closed_closes_missing_and_keeps_present():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [make_job(job_id="1"), make_job(job_id="2"), make_job(job_id="3")])
    db.mark_closed(conn, "greenhouse", "cohere", ["1", "2"])
    assert _get_row(conn, "greenhouse", "cohere", "1")["status"] == "active"
    assert _get_row(conn, "greenhouse", "cohere", "2")["status"] == "active"
    assert _get_row(conn, "greenhouse", "cohere", "3")["status"] == "closed"


def test_mark_closed_with_empty_active_closes_all():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [make_job(job_id="1"), make_job(job_id="2")])
    db.mark_closed(conn, "greenhouse", "cohere", [])
    assert _get_row(conn, "greenhouse", "cohere", "1")["status"] == "closed"
    assert _get_row(conn, "greenhouse", "cohere", "2")["status"] == "closed"


def test_reappearing_job_flips_back_to_active():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [make_job()])
    db.mark_closed(conn, "greenhouse", "cohere", [])
    assert _get_row(conn, "greenhouse", "cohere", "1")["status"] == "closed"
    db.upsert_jobs(conn, [make_job()])
    assert _get_row(conn, "greenhouse", "cohere", "1")["status"] == "active"


def test_get_unnotified_only_active():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [make_job(job_id="1"), make_job(job_id="2")])
    db.mark_notified(conn, [("greenhouse", "cohere", "1")])
    unnotified = db.get_unnotified(conn)
    assert [r["job_id"] for r in unnotified] == ["2"]


def test_stats_totals():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [make_job(job_id="1"), make_job(job_id="2")])
    db.mark_closed(conn, "greenhouse", "cohere", ["1"])
    s = db.stats(conn)
    assert s["total"] == 2
    assert s["active"] == 1
    assert s["closed"] == 1
    assert s["unnotified"] == 1
