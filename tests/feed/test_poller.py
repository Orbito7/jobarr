"""Company polling: what an empty, partial or failed fetch does to stored jobs. No network."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from jobarr.feed import db, poller
import pytest

from jobarr.feed.config import Company, CompanyRegistry, Settings
from jobarr.plugin_api import Job, PartialFetch
from jobarr.plugins import greenhouse, workday


COHERE = Company(ats="greenhouse", name="Cohere", slug="cohere")
NVIDIA = Company(ats="workday", name="NVIDIA", tenant="nvidia", wd="wd5", site="Site")


def job(job_id: str, ats: str = "greenhouse", company: str = "cohere") -> Job:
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


def _statuses(conn, ats, company):
    rows = conn.execute(
        "SELECT job_id, status FROM jobs WHERE ats=? AND company=? ORDER BY job_id",
        (ats, company),
    ).fetchall()
    return {r["job_id"]: r["status"] for r in rows}


def _age_rows(conn, hours: int) -> None:
    old = (datetime.now(timezone.utc) - timedelta(hours=hours)).replace(microsecond=0).isoformat()
    conn.execute("UPDATE jobs SET last_seen = ?", (old,))
    conn.commit()


def test_normal_fetch_still_closes_what_is_missing(monkeypatch, builtins):
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1"), job("2"), job("3")])
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda company: [job("1"), job("2")])
    r = poller._poll_company(conn, COHERE, builtins)
    assert r.ok and r.count == 2 and r.closed == 1
    assert _statuses(conn, "greenhouse", "cohere") == {"1": "active", "2": "active", "3": "closed"}


def test_empty_fetch_keeps_recently_seen_jobs_and_reports_failure(monkeypatch, builtins):
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1"), job("2")])
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda company: [])
    r = poller._poll_company(conn, COHERE, builtins)
    assert not r.ok and r.closed == 0
    assert "0 jobs" in r.error and "2" in r.error
    assert _statuses(conn, "greenhouse", "cohere") == {"1": "active", "2": "active"}


def test_empty_fetch_closes_jobs_not_seen_for_a_day(monkeypatch, builtins):
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1"), job("2")])
    _age_rows(conn, poller.EMPTY_GRACE_HOURS + 1)
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda company: [])
    r = poller._poll_company(conn, COHERE, builtins)
    assert r.ok and r.closed == 2
    assert _statuses(conn, "greenhouse", "cohere") == {"1": "closed", "2": "closed"}


def test_empty_fetch_for_a_company_with_no_active_jobs_is_ok(monkeypatch, builtins):
    conn = db.connect(":memory:")
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda company: [])
    r = poller._poll_company(conn, COHERE, builtins)
    assert r.ok and r.count == 0 and r.closed == 0


def test_failed_fetch_closes_nothing(monkeypatch, builtins):
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1")])

    def boom(company):
        raise ValueError("greenhouse/cohere: unexpected response shape")

    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", boom)
    r = poller._poll_company(conn, COHERE, builtins)
    assert not r.ok and "unexpected response shape" in r.error
    assert _statuses(conn, "greenhouse", "cohere") == {"1": "active"}


def test_partial_fetch_stores_what_came_back_and_closes_nothing(monkeypatch, builtins):
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1", "workday", "nvidia"), job("2", "workday", "nvidia")])

    def partial(target):
        raise PartialFetch([job("1", "workday", "nvidia"), job("9", "workday", "nvidia")],
                           "workday/nvidia: got 2 of 40 postings")

    monkeypatch.setattr(workday.PLUGIN, "fetch", partial)
    r = poller._poll_company(conn, NVIDIA, builtins)
    assert not r.ok and r.count == 2 and r.inserted == 1 and r.closed == 0
    assert "got 2 of 40" in r.error
    assert _statuses(conn, "workday", "nvidia") == {"1": "active", "2": "active", "9": "active"}


# --- core's rules for what a plug-in returns --------------------------------

def _fake_reg(**boards):
    """A registry of fake board plug-ins: key -> fetch function (or a plug-in object)."""
    from jobarr.plugins import Loaded, Registry
    reg = Registry()
    for key, fetch in boards.items():
        plugin = fetch if hasattr(fetch, "fetch") else type(
            "P", (), {"api": 2, "key": key, "label": key.title(), "fetch": staticmethod(fetch)})()
        reg._by_key[key] = Loaded(key, key.title(), plugin, {})
    return reg


def _rows(conn):
    return conn.execute("SELECT ats, company, job_id, status FROM jobs ORDER BY ats, company, job_id").fetchall()


def test_core_sets_ats_and_company_and_drops_bad_ids(builtins):
    conn = db.connect(":memory:")

    def fetch(target):
        return [job("1", ats="other", company="x"), job("", ats="other"), job("2", company="y"),
                job("1", company="z"), job("  ")]

    r = poller._poll_company(conn, Company(ats="fake", name="Fake Co", slug="fakeco"),
                             _fake_reg(fake=fetch))
    assert r.ok and r.count == 2
    assert [(x["ats"], x["company"], x["job_id"]) for x in _rows(conn)] == [
        ("fake", "fakeco", "1"), ("fake", "fakeco", "2")]
    first = conn.execute("SELECT company_name FROM jobs WHERE job_id='1'").fetchone()
    assert first["company_name"] == "X"          # the first job of id 1 was the one kept


def test_a_raising_plugin_does_not_stop_the_poll():
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("old", ats="bad", company="badco")])

    def boom(target):
        raise ValueError("it broke")

    reg = _fake_reg(bad=boom, good=lambda target: [job("a"), job("b")])
    registry = CompanyRegistry(companies=[Company(ats="bad", name="Bad", slug="badco"),
                                          Company(ats="good", name="Good", slug="goodco")])
    results = poller.poll_all(conn, registry, Settings(), reg=reg)
    assert [r.ok for r in results] == [False, True]
    assert "it broke" in results[0].error
    assert {(x["ats"], x["company"], x["job_id"], x["status"]) for x in _rows(conn)} == {
        ("bad", "badco", "old", "active"), ("good", "goodco", "a", "active"),
        ("good", "goodco", "b", "active")}


def test_a_plugin_that_exits_is_that_sources_failure_and_the_poll_goes_on():
    conn = db.connect(":memory:")

    def quits(target):
        raise SystemExit(3)

    reg = _fake_reg(bad=quits, good=lambda target: [job("a")])
    registry = CompanyRegistry(companies=[Company(ats="bad", name="Bad", slug="badco"),
                                          Company(ats="good", name="Good", slug="goodco")])
    results = poller.poll_all(conn, registry, Settings(), reg=reg)
    assert [r.ok for r in results] == [False, True]
    assert results[0].error == "3"


def test_ctrl_c_in_a_plugin_still_stops_the_poll():
    conn = db.connect(":memory:")

    def stop(target):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        poller._poll_company(conn, Company(ats="bad", name="Bad", slug="badco"), _fake_reg(bad=stop))


@pytest.mark.parametrize("junk", ["x", [1, 2], None, {"a": 1}, [job("1"), "x"]])
def test_junk_return_is_a_failed_result(junk):
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1", ats="fake", company="fakeco")])
    r = poller._poll_company(conn, Company(ats="fake", name="F", slug="fakeco"),
                             _fake_reg(fake=lambda target: junk))
    assert not r.ok and "list of Job" in r.error
    assert [(x["job_id"], x["status"]) for x in _rows(conn)] == [("1", "active")]


def test_junk_in_a_partial_fetch_stores_nothing():
    conn = db.connect(":memory:")

    def fetch(target):
        raise PartialFetch("not jobs", "half")

    r = poller._poll_company(conn, Company(ats="fake", name="F", slug="fakeco"), _fake_reg(fake=fetch))
    assert not r.ok and _rows(conn) == []


def test_a_standalone_plugin_keeps_each_jobs_company_and_dedupes_by_company_and_id():
    conn = db.connect(":memory:")
    plugin = type("P", (), {"api": 2, "key": "feedy", "label": "Feedy", "needs_target": False,
                            "fetch": staticmethod(lambda t: [
                                job("1", ats="zzz", company="acme"), job("1", company="beta"),
                                job("1", company="acme"), job("2", company="")])})()
    r = poller._poll_feed(conn, "feedy", Settings(), _fake_reg(feedy=plugin))
    assert r.ok and r.count == 2
    assert [(x["ats"], x["company"], x["job_id"]) for x in _rows(conn)] == [
        ("feedy", "acme", "1"), ("feedy", "beta", "1")]


def test_simplify_rows_keep_their_keys(monkeypatch, builtins):
    """An existing row (stored before plug-ins) stays active under the same key after a poll."""
    from jobarr.plugins import simplify
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1", ats="simplify", company="acme")])
    monkeypatch.setattr(simplify, "get_json", lambda url, **kw: [
        {"active": True, "company_name": "Acme", "id": "1", "title": "Intern", "url": "http://x"},
        {"active": True, "company_name": "Beta Co", "id": "7", "title": "Intern", "url": "http://y"}])
    r = poller._poll_feed(conn, "simplify", Settings(), builtins)
    assert r.ok and r.inserted == 1 and r.updated == 1 and r.closed == 0
    assert [(x["company"], x["job_id"], x["status"]) for x in _rows(conn)] == [
        ("acme", "1", "active"), ("beta co", "7", "active")]


def test_unknown_ats_does_not_stop_the_poll(tmp_path, monkeypatch, builtins):
    from jobarr.feed.config import load_companies
    (tmp_path / "companies.yml").write_text(
        "companies:\n"
        "  - {name: Odd, ats: nosuch, slug: odd}\n"
        "  - {name: Cohere, ats: greenhouse, slug: cohere}\n"
        "feeds: [alsonosuch]\n", encoding="utf-8")
    registry = load_companies(tmp_path / "companies.yml")
    assert [c.ats for c in registry.companies] == ["nosuch", "greenhouse"]
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("9", ats="nosuch", company="odd")])
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda target: [job("1")])
    results = poller.poll_all(conn, registry, Settings(), reg=builtins)
    assert [(r.company_key, r.ok) for r in results] == [
        ("nosuch/odd", False), ("greenhouse/cohere", True), ("alsonosuch", False)]
    assert results[0].error == "no plug-in for nosuch"
    assert ("nosuch", "odd", "9", "active") in [tuple(x) for x in _rows(conn)]


def test_load_plugins_without_an_app_config_loads_the_built_ins(monkeypatch, tmp_path, caplog):
    from jobarr import plugins
    monkeypatch.setattr(plugins, "BUILTIN", ("greenhouse", "lever"))
    monkeypatch.setenv("JOBARR_CONFIG", str(tmp_path / "missing.yml"))
    monkeypatch.setenv("JOBHUB_CONFIG", str(tmp_path / "missing.yml"))
    with caplog.at_level("INFO"):
        reg = poller.load_plugins()
    assert reg.keys() == ["greenhouse", "lever"]
    assert "built-in plug-ins only" in caplog.text


def test_a_broken_app_config_is_a_warning_not_info(monkeypatch, tmp_path, caplog):
    from jobarr import plugins
    monkeypatch.setattr(plugins, "BUILTIN", ("greenhouse",))
    bad = tmp_path / "bad.yml"
    bad.write_text("jobs_page: [unclosed\n")
    monkeypatch.setenv("JOBARR_CONFIG", str(bad))
    monkeypatch.setenv("JOBHUB_CONFIG", str(bad))
    with caplog.at_level("INFO"):
        reg = poller.load_plugins()
    assert reg.keys() == ["greenhouse"]
    warned = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warned) == 1 and "failed to load" in warned[0].getMessage()


def test_poller_skips_an_off_board_and_closes_nothing(monkeypatch, builtins):
    conn = db.connect(":memory:")
    db.upsert_jobs(conn, [job("1"), job("2")])
    called = []
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda company: called.append(1) or [])
    db.set_plugin_enabled(conn, "greenhouse", False)
    results = poller.poll_all(conn, CompanyRegistry(companies=[COHERE], feeds=[]),
                              Settings(), reg=builtins)
    assert [(r.ok, r.error) for r in results] == [(False, "skipped: plug-in is off")]
    assert called == []
    assert _statuses(conn, "greenhouse", "cohere") == {"1": "active", "2": "active"}
    db.set_plugin_enabled(conn, "greenhouse", True)
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda company: [job("1")])
    assert poller.poll_all(conn, CompanyRegistry(companies=[COHERE], feeds=[]),
                           Settings(), reg=builtins)[0].ok


def test_poller_skips_an_off_feed(monkeypatch, builtins):
    conn = db.connect(":memory:")
    db.set_plugin_enabled(conn, "simplify", False)
    results = poller.poll_all(conn, CompanyRegistry(companies=[], feeds=["simplify"]),
                              Settings(), reg=builtins)
    assert [(r.company_key, r.error) for r in results] == [("simplify", "skipped: plug-in is off")]
