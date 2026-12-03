"""The Home summary: headline, status breakdown, waiting list, weeks, To do."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

import pytest

from jobarr import applications as apps
from jobarr import home, runs

TODAY = date(2026, 11, 4)


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    apps.ensure_table(c)
    yield c
    c.close()


def _local(day: date, hour: int = 12) -> str:
    """A UTC timestamp for `hour` local time on `day`."""
    return datetime.combine(day, time(hour)).astimezone().astimezone(timezone.utc).isoformat(
        timespec="seconds")


def _sent(conn, company, days_ago, status="applied", hour=12, key=None):
    i = apps.record_applied(conn, posting_key=key or f"k/{company}", company=company, role="R",
                            source="x", posting_url=None, via="mark_applied",
                            at=_local(TODAY - timedelta(days=days_ago), hour))
    if status != "applied":
        apps.set_status(conn, i, status, "home")
    return i


def _seed(conn):
    _sent(conn, "A", 1)                  # week, month, all
    _sent(conn, "B", 3, "rejected")      # week
    _sent(conn, "C", 10, "OA")           # month
    _sent(conn, "D", 20, "interview")    # month
    _sent(conn, "E", 40, "offer")        # all only
    _sent(conn, "F", 50)                 # all only
    apps.record_prepared(conn, posting_key="k/P", company="P", role="R", source="x",
                         posting_url=None, fit_notes="", run_id=None)  # never counted


def test_headline_counts_per_range(cfg, conn):
    _seed(conn)
    allr = home.summary(cfg, conn, "all", TODAY)["headline"]
    assert allr == {"applications": 6, "heard_back": 4, "interviews": 2, "this_week": 2}
    month = home.summary(cfg, conn, "month", TODAY)["headline"]
    assert month == {"applications": 4, "heard_back": 3, "interviews": 1, "this_week": 2}
    week = home.summary(cfg, conn, "week", TODAY)["headline"]
    assert week == {"applications": 2, "heard_back": 1, "interviews": 0, "this_week": 2}


def test_status_order_and_zeroes(cfg, conn):
    _seed(conn)
    s = home.summary(cfg, conn, "week", TODAY)["statuses"]
    assert {x["status"]: x["count"] for x in s} == {
        "applied": 1, "rejected": 1, "ghosted": 0, "closed": 0, "withdrew": 0, "OA": 0,
        "interview": 0, "offer": 0, "declined": 0}


def test_since_is_earliest_local_applied_date(cfg, conn):
    _seed(conn)
    assert home.summary(cfg, conn, "all", TODAY)["since"] == (TODAY - timedelta(days=50)).isoformat()


def test_waiting_oldest_first_limit_5(cfg, conn):
    ids = [_sent(conn, f"W{n}", 30 - n) for n in range(7)]
    w = home.summary(cfg, conn, "week", TODAY)["waiting"]  # ignores the range
    assert w["total"] == 7
    assert [r["id"] for r in w["rows"]] == ids[:5]


def test_weeks_eight_buckets_current_last(cfg, conn):
    _sent(conn, "A", 0)
    _sent(conn, "B", 6)
    _sent(conn, "C", 7)
    _sent(conn, "D", 55)
    _sent(conn, "E", 56)  # outside the 8 weeks
    weeks = home.summary(cfg, conn, "week", TODAY)["weeks"]
    assert len(weeks) == 8
    assert weeks[-1] == {"start": (TODAY - timedelta(days=6)).isoformat(), "count": 2}
    assert weeks[-2] == {"start": (TODAY - timedelta(days=13)).isoformat(), "count": 1}
    assert weeks[0] == {"start": (TODAY - timedelta(days=55)).isoformat(), "count": 1}


def test_range_edges_local_date(cfg, conn):
    _sent(conn, "In", 6, hour=0)    # 00:00 local, 6 days ago -> in the week
    _sent(conn, "Out", 7, hour=23)  # 23:00 local, 7 days ago -> out
    _sent(conn, "M", 29, hour=0)
    _sent(conn, "N", 30, hour=23)
    s = home.summary(cfg, conn, "week", TODAY)
    assert s["headline"]["applications"] == 1 and s["headline"]["this_week"] == 1
    assert s["weeks"][-1]["count"] == 1
    assert home.summary(cfg, conn, "month", TODAY)["headline"]["applications"] == 3


def test_empty_db_since_null(cfg, conn):
    s = home.summary(cfg, conn, "all", TODAY)
    assert s["since"] is None
    assert s["headline"] == {"applications": 0, "heard_back": 0, "interviews": 0, "this_week": 0}
    assert s["waiting"] == {"total": 0, "rows": []}
    assert [w["count"] for w in s["weeks"]] == [0] * 8


def test_todo_lists_oa_and_interview(cfg, conn):
    _seed(conn)
    todo = home.summary(cfg, conn, "week", TODAY)["todo"]
    assert [x["company"] for x in todo["oa"]] == ["C"]
    assert [x["company"] for x in todo["interview"]] == ["D"]
    assert todo["needs_answers"] == [] and todo["ready"] == 0 and todo["low_fit"] == 0


def test_home_endpoint(app, cfg):
    c = app.test_client()
    r = c.get("/api/home")
    assert r.status_code == 200 and r.get_json()["range"] == "all"
    assert c.get("/api/home?range=week").get_json()["range"] == "week"


def test_bad_range_400(app):
    r = app.test_client().get("/api/home?range=year")
    assert r.status_code == 400 and r.get_json()["ok"] is False


def test_home_counts_held_up(client_with_demo, cfg, conn):
    from jobarr.autopilot import set_held_up
    from tests.test_autopilot import JID, SRC, _ready
    _ready(cfg, conn)
    set_held_up(conn, SRC, JID, "x", "submit")
    todo = client_with_demo.get("/api/home").get_json()["todo"]
    assert todo["held_up"] == 1


def test_home_needs_answers_carry_source_and_ref(client_with_demo, cfg, conn):
    from tests.test_autopilot import JID, SRC, _ready
    _ready(cfg, conn, questions=["Which project?"])
    na = client_with_demo.get("/api/home").get_json()["todo"]["needs_answers"]
    assert [(n["source"], n["job_id"], n["company"], n["ref"]) for n in na] == [
        (SRC, JID, "acme", f"REF-{JID}")]


def test_declined_counts_as_heard_and_interview(cfg, conn):
    _sent(conn, "A", 1, "declined")
    h = home.summary(cfg, conn, "all", TODAY)["headline"]
    assert h["heard_back"] == 1 and h["interviews"] == 1


def _waiting(cfg, conn):
    return home.summary(cfg, conn, "all", TODAY)["waiting"]["total"]


def test_ghosted_leaves_waiting(cfg, conn):
    i = _sent(conn, "A", 1)
    assert _waiting(cfg, conn) == 1
    apps.set_status(conn, i, "ghosted", "home")
    s = home.summary(cfg, conn, "all", TODAY)
    assert s["waiting"]["total"] == 0
    assert {x["status"]: x["count"] for x in s["statuses"]}["ghosted"] == 1


def test_undo_ghosted_returns_to_waiting(cfg, conn):
    i = _sent(conn, "A", 1)
    ev = apps.set_status(conn, i, "ghosted", "home")
    assert _waiting(cfg, conn) == 0
    apps.undo(conn, ev)
    assert _waiting(cfg, conn) == 1


def test_closed_without_applied_at_not_counted(cfg, conn):
    i = apps.record_prepared(conn, posting_key="k/P", company="P", role="R", source="x",
                             posting_url=None, fit_notes="", run_id=None)
    apps.set_status(conn, i, "closed", "home")
    assert home.summary(cfg, conn, "all", TODAY)["headline"]["applications"] == 0


def test_statuses_order(cfg, conn):
    summary = home.summary(cfg, conn, "all", TODAY)
    assert [x["status"] for x in summary["statuses"]] == [
        "applied", "ghosted", "rejected", "closed", "withdrew", "OA", "interview", "offer",
        "declined"]
