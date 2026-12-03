"""The applications table: keyed writes, status events and undo."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from jobarr import applications as apps
from jobarr import runs


@pytest.fixture
def conn(tmp_path):
    c = runs.connect(str(tmp_path / "jobhub.db"))
    apps.ensure_table(c)
    yield c
    c.close()


def _prep(conn, key="demo/acme/1", fit="fit 7/10", run_id=1):
    return apps.record_prepared(conn, posting_key=key, company="Acme", role="SWE Co-op",
                                source="demo", posting_url=None, fit_notes=fit, run_id=run_id)


def _applied(conn, key="demo/acme/1", via="mark_applied", at=None):
    return apps.record_applied(conn, posting_key=key, company="Acme", role="SWE Co-op",
                               source="demo", posting_url=None, via=via, at=at)


def test_prepared_then_rerun_updates_same_row(conn):
    a = _prep(conn, fit="fit 5/10")
    b = _prep(conn, fit="fit 8/10", run_id=2)
    assert a == b
    rows = apps.list_apps(conn)
    assert len(rows) == 1
    assert rows[0]["fit_notes"] == "fit 8/10" and rows[0]["run_id"] == 2
    assert rows[0]["status"] == "prepared" and rows[0]["applied_at"] is None


def test_rerun_never_touches_notes_or_sent_status(conn):
    i = _prep(conn)
    apps.set_notes(conn, i, "mine")
    apps.set_status(conn, i, "applied", "home")
    _prep(conn, fit="fit 9/10", run_id=3)
    row = apps.get(conn, i)
    assert row["status"] == "applied"
    assert row["notes"] == "mine"
    assert row["fit_notes"] == "fit 9/10" and row["run_id"] == 3


def test_applied_creates_row_when_missing(conn):
    i = _applied(conn)
    row = apps.get(conn, i)
    assert row["status"] == "applied" and row["applied_at"]
    assert row["posting_key"] == "demo/acme/1"


def test_applied_advances_prepared(conn):
    i = _prep(conn)
    assert _applied(conn) == i
    assert apps.get(conn, i)["status"] == "applied"
    assert len(apps.list_apps(conn)) == 1


def test_applied_noop_when_already_rejected(conn):
    i = _applied(conn)
    apps.set_status(conn, i, "rejected", "home")
    assert _applied(conn) == i
    assert apps.get(conn, i)["status"] == "rejected"


def test_applied_uses_given_time(conn):
    i = _applied(conn, at="2026-10-01T19:00:00+00:00")
    assert apps.get(conn, i)["applied_at"] == "2026-10-01T19:00:00+00:00"


def test_applied_at_set_once(conn):
    i = _prep(conn)
    apps.set_status(conn, i, "applied", "tracker")
    first = apps.get(conn, i)["applied_at"]
    assert first
    conn.execute("UPDATE applications SET applied_at=? WHERE id=?", ("2026-09-01T00:00:00+00:00", i))
    apps.set_status(conn, i, "OA", "home")
    apps.set_status(conn, i, "applied", "tracker")
    assert apps.get(conn, i)["applied_at"] == "2026-09-01T00:00:00+00:00"


def test_undo_restores_status_and_applied_at(conn):
    i = _prep(conn)
    ev = apps.set_status(conn, i, "applied", "home")
    row = apps.undo(conn, ev)
    assert row["status"] == "prepared"
    assert row["applied_at"] is None
    assert not row["archived"]


def test_undo_archives_created_row(conn):
    i = _applied(conn)
    ev = conn.execute("SELECT max(id) FROM application_events WHERE application_id=?", (i,)).fetchone()[0]
    row = apps.undo(conn, ev)
    assert row["archived"] == 1
    assert apps.list_apps(conn) == []
    # the key is free again
    j = _applied(conn)
    assert j != i


def test_undo_refuses_when_not_latest(conn):
    i = _applied(conn)
    first = apps.set_status(conn, i, "OA", "home")
    apps.set_status(conn, i, "interview", "tracker")
    with pytest.raises(apps.AppError):
        apps.undo(conn, first)
    assert apps.get(conn, i)["status"] == "interview"


def test_unmark_applied_reverts_mark_only(conn):
    i = _prep(conn)
    _applied(conn)
    assert apps.unmark_applied(conn, "demo/acme/1") is True
    assert apps.get(conn, i)["status"] == "prepared"

    _applied(conn)
    apps.set_status(conn, i, "OA", "home")
    assert apps.unmark_applied(conn, "demo/acme/1") is False
    assert apps.get(conn, i)["status"] == "OA"


def test_unmark_applied_archives_row_the_mark_created(conn):
    i = _applied(conn, via="autopilot")
    assert apps.unmark_applied(conn, "demo/acme/1") is True
    assert apps.get(conn, i)["archived"] == 1


def test_unmark_applied_missing_key(conn):
    assert apps.unmark_applied(conn, "nope/x/1") is False


def test_key_unique_but_none_allowed(conn):
    a = _prep(conn, key=None)
    b = _prep(conn, key=None)
    assert a != b
    assert len(apps.list_apps(conn)) == 2


def test_set_status_rejects_unknown(conn):
    i = _prep(conn)
    with pytest.raises(apps.AppError, match="Unknown status: maybe"):
        apps.set_status(conn, i, "maybe", "home")


def test_set_status_missing_row(conn):
    with pytest.raises(apps.AppError):
        apps.set_status(conn, 999, "applied", "home")


def test_list_filters_status_newest_first(conn):
    _prep(conn, key="a/b/1")
    j = _applied(conn, key="a/b/2")
    conn.execute("UPDATE applications SET created_at='2030-01-01T00:00:00+00:00' WHERE id=?", (j,))
    rows = apps.list_apps(conn)
    assert rows[0]["id"] == j
    assert [r["id"] for r in apps.list_apps(conn, status="applied")] == [j]


def test_same_status_returns_none(conn):
    i = _applied(conn)
    assert apps.set_status(conn, i, "applied", "home") is None


def _keyless(conn, key=None, company="Acme", role="SWE Co-op", status="prepared"):
    i = apps.record_prepared(conn, posting_key=None, company=company, role=role, source="csv",
                             posting_url=None, fit_notes="", run_id=None)
    if key is not None:
        conn.execute("UPDATE applications SET posting_key=? WHERE id=?", (key, i))
    if status != "prepared":
        apps.set_status(conn, i, status, "tracker")
    return i


def test_applied_adopts_keyless_row_by_company_and_role(conn):
    i = _keyless(conn)
    assert _applied(conn, key="greenhouse/acme/1") == i
    row = apps.get(conn, i)
    assert row["status"] == "applied" and row["posting_key"] == "greenhouse/acme/1"
    assert len(apps.list_apps(conn)) == 1


def test_applied_adopts_url_keyed_row(conn):
    i = _keyless(conn, key="https://jobs.example/acme/1")
    assert _applied(conn, key="greenhouse/acme/1") == i
    assert apps.get(conn, i)["posting_key"] == "greenhouse/acme/1"


def test_prepared_adopts_keyless_row(conn):
    i = _keyless(conn, status="applied")
    assert _prep(conn, key="greenhouse/acme/1") == i
    row = apps.get(conn, i)
    assert row["status"] == "applied" and row["posting_key"] == "greenhouse/acme/1"


def test_adopt_needs_exact_company_and_a_unique_hit(conn):
    _keyless(conn, company="Acme Corp")          # different company: not adopted
    _keyless(conn, company="Acme", role="SWE Co-op")
    _keyless(conn, company="Acme", role="SWE Co-op")  # two hits: ambiguous
    j = _applied(conn, key="greenhouse/acme/1")
    assert len(apps.list_apps(conn)) == 4
    assert apps.get(conn, j)["posting_key"] == "greenhouse/acme/1"


def test_adopt_skips_rows_keyed_to_another_job(conn):
    other = _applied(conn, key="lever/acme/9")
    j = _applied(conn, key="greenhouse/acme/1")
    assert j != other


def _age_applied(conn, app_id, days):
    old = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    conn.execute("UPDATE applications SET applied_at=? WHERE id=?", (old, app_id))


def test_prepared_does_not_adopt_an_old_applied_row(conn):
    # last term's application, same company and role: a new posting gets its own row
    old = _keyless(conn, status="applied")
    _age_applied(conn, old, 100)
    new = _prep(conn, key="greenhouse/acme/1", run_id=9)
    assert new != old
    kept = apps.get(conn, old)
    assert kept["posting_key"] is None and kept["status"] == "applied" and kept["run_id"] is None
    fresh = apps.get(conn, new)
    assert fresh["status"] == "prepared" and fresh["posting_key"] == "greenhouse/acme/1"


def test_applied_does_not_adopt_an_old_applied_row(conn):
    old = _keyless(conn, status="rejected")
    _age_applied(conn, old, 100)
    new = _applied(conn, key="greenhouse/acme/1")
    assert new != old
    assert apps.get(conn, old)["status"] == "rejected"
    assert apps.get(conn, new)["status"] == "applied"
    assert len(apps.list_apps(conn)) == 2


def test_adopts_a_sent_row_applied_within_60_days(conn):
    recent = _keyless(conn, status="applied")
    _age_applied(conn, recent, 59)
    assert _prep(conn, key="greenhouse/acme/1") == recent


def test_adopts_an_old_row_that_was_never_sent(conn):
    # blank or prepared rows are adopted whatever their age (they have no applied_at)
    i = _keyless(conn)
    conn.execute("UPDATE applications SET created_at='2025-01-01T00:00:00+00:00' WHERE id=?", (i,))
    assert _applied(conn, key="greenhouse/acme/1") == i


def test_old_applied_row_does_not_block_adopting_the_prepared_one(conn):
    old = _keyless(conn, status="applied")
    _age_applied(conn, old, 100)
    current = _keyless(conn)
    assert _applied(conn, key="greenhouse/acme/1") == current
    assert apps.get(conn, old)["posting_key"] is None


def test_sent_row_with_unreadable_applied_at_is_not_adopted(conn):
    odd = _keyless(conn, status="applied")
    conn.execute("UPDATE applications SET applied_at='last spring' WHERE id=?", (odd,))
    assert _prep(conn, key="greenhouse/acme/1") != odd


def test_remove_hides_row_and_undo_restores(conn):
    i = _applied(conn)
    apps.set_notes(conn, i, "mine")
    ev = apps.remove(conn, i, "tracker")
    assert apps.list_apps(conn) == []
    assert apps.find(conn, "demo/acme/1") is None
    row = apps.undo(conn, ev)
    assert row["archived"] == 0 and row["status"] == "applied" and row["notes"] == "mine"
    assert apps.find(conn, "demo/acme/1")["id"] == i


def test_remove_missing_or_removed_row(conn):
    with pytest.raises(apps.AppError):
        apps.remove(conn, 999, "tracker")
    i = _applied(conn)
    apps.remove(conn, i, "tracker")
    with pytest.raises(apps.AppError):
        apps.remove(conn, i, "tracker")


def test_undo_remove_refuses_when_key_taken_again(conn):
    i = _applied(conn)
    ev = apps.remove(conn, i, "tracker")
    j = _applied(conn)  # marked applied again: a fresh row holds the key
    assert j != i
    with pytest.raises(apps.AppError, match="already back in the Tracker"):
        apps.undo(conn, ev)
    assert apps.get(conn, i)["archived"] == 1


def test_removed_row_is_not_unmarked(conn):
    i = _applied(conn)
    apps.remove(conn, i, "tracker")
    assert apps.unmark_applied(conn, "demo/acme/1") is False
