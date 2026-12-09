"""Fetching a feed job's description from its link: board plug-in, JSON-LD, HTML, the
mismatch guard, the cache and a failed fetch. No network: the HTTP layer is patched."""

from __future__ import annotations

import json

import pytest

from jobarr import jd, jd_fetch
from jobarr import db as jw_db
from jobarr.plugins import greenhouse as gh_mod
from tests.conftest import insert_job

GH_URL = "https://job-boards.greenhouse.io/wurl/jobs/4242"
LONG = "Build and run data pipelines for streaming video. " * 12


@pytest.fixture(autouse=True)
def _loaded(builtins):
    return builtins


@pytest.fixture
def calls(monkeypatch):
    """Patches the page fetch; the list records each URL asked for."""
    seen: list[str] = []

    def fake(url, **kw):
        seen.append(url)
        return fake.page

    fake.page = ""
    monkeypatch.setattr(jd_fetch, "_fetch_page", fake)
    monkeypatch.setattr(jd_fetch.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", port))])
    fake.seen = seen
    return fake


def _row(cfg, url="https://example.com/jobs/1", **kw):
    conn = jw_db.read_conn(cfg.db_path) if __import__("os").path.exists(cfg.db_path) else None
    if conn is None or jw_db.get_job(conn, "simplify", "wurl", "s1") is None:
        insert_job(cfg, ats="simplify", company="wurl", company_name="Wurl", job_id="s1",
                   title="Data Engineer Intern", url=url, raw=json.dumps({"id": "s1"}), **kw)
    if conn is not None:
        conn.close()
    conn = jw_db.read_conn(cfg.db_path)
    try:
        return jw_db.get_job(conn, "simplify", "wurl", "s1")
    finally:
        conn.close()


def _cached(cfg):
    conn = jw_db.read_conn(cfg.db_path)
    try:
        return json.loads(jw_db.get_job(conn, "simplify", "wurl", "s1")["raw"]).get(jd.CACHED_KEY)
    finally:
        conn.close()


def _ld(**posting) -> str:
    base = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Data Engineer Intern",
            "description": "<p>" + LONG + "</p>", "hiringOrganization": {"name": "Wurl, Inc."}}
    base.update(posting)
    return f'<html><head><script type="application/ld+json">{json.dumps(base)}</script></head></html>'


def _greenhouse(monkeypatch, jobs):
    body = {"jobs": jobs}
    monkeypatch.setattr(gh_mod, "get_json", lambda url, **kw: body)


def test_board_link_uses_plugin_job_text(cfg, monkeypatch, calls):
    _greenhouse(monkeypatch, [
        {"id": 1, "title": "Other", "content": "&lt;p&gt;nope&lt;/p&gt;"},
        {"id": 4242, "title": "Data Engineer Intern", "content": "&lt;p&gt;Pipelines &amp;amp; more&lt;/p&gt;"},
    ])
    out = jd.extract_jd(_row(cfg, GH_URL), cfg)
    assert not out.needs_paste and out.text.startswith("Pipelines") and "<" not in out.text
    assert out.source == "link:board:greenhouse"
    assert calls.seen == []  # the page itself was not fetched


def test_board_for_another_company_is_rejected(cfg, monkeypatch, calls):
    calls.page = ""
    _greenhouse(monkeypatch, [{"id": 4242, "title": "Technical Art Intern", "content": "&lt;p&gt;Art&lt;/p&gt;"}])
    out = jd.extract_jd(_row(cfg, "https://job-boards.greenhouse.io/zynga/jobs/4242"), cfg)
    assert out.needs_paste and out.text == jd.PLACEHOLDER
    assert "different posting (Technical Art Intern at zynga)" in out.reason
    assert _cached(cfg) is None


def test_json_ld_posting(cfg, calls):
    calls.page = _ld()
    out = jd.extract_jd(_row(cfg), cfg)
    assert not out.needs_paste and out.source == "link:json-ld"
    assert out.text.startswith("Build and run data pipelines")


def test_json_ld_in_graph_with_string_organization(cfg, calls):
    node = {"@type": "JobPosting", "title": "Data Engineer Intern", "description": LONG,
            "hiringOrganization": "Wurl"}
    calls.page = ('<script type="application/ld+json">'
                  + json.dumps({"@graph": [{"@type": "WebSite"}, node]}) + "</script>")
    assert jd.extract_jd(_row(cfg), cfg).text.startswith("Build and run")


def test_json_ld_company_mismatch_rejected(cfg, calls):
    calls.page = _ld(title="Technical Art Intern", hiringOrganization={"name": "Zynga"})
    out = jd.extract_jd(_row(cfg), cfg)
    assert out.needs_paste
    assert out.reason == "The link points to a different posting (Technical Art Intern at Zynga)"
    assert _cached(cfg) is None


def test_json_ld_same_company_other_title_rejected(cfg, calls):
    calls.page = _ld(title="Senior Accountant")
    assert "different posting" in jd.extract_jd(_row(cfg), cfg).reason


def test_unsure_is_accepted(cfg, calls):
    # no organization, a title that shares a word and an abbreviation of the company
    calls.page = _ld(title="Data Engineering Intern, Summer 2027", hiringOrganization=None)
    assert not jd.extract_jd(_row(cfg), cfg).needs_paste


def test_html_fallback_strips_scripts(cfg, calls):
    calls.page = ("<html><head><title>Wurl careers</title><style>.x{}</style></head><body>"
                  "<script>var secret = 1;</script><h1>Data Engineer Intern at Wurl</h1><p>"
                  + LONG + "</p></body></html>")
    out = jd.extract_jd(_row(cfg), cfg)
    assert out.source == "link:html" and "secret" not in out.text and "Wurl" in out.text


def test_html_page_of_another_company_rejected(cfg, calls):
    calls.page = "<html><body><h1>Technical Art Intern</h1><p>" + "Zynga makes games. " * 30 + "</p></body></html>"
    out = jd.extract_jd(_row(cfg), cfg)
    assert out.needs_paste and "different posting" in out.reason


def test_short_page_is_not_a_description(cfg, calls):
    calls.page = "<html><body>Please enable JavaScript</body></html>"
    out = jd.extract_jd(_row(cfg), cfg)
    assert out.needs_paste and out.reason == "The page has no readable description"


def test_fetch_failure_gives_placeholder(cfg, monkeypatch):
    def boom(url, **kw):
        raise RuntimeError("timed out")

    monkeypatch.setattr(jd_fetch, "_fetch_page", boom)
    monkeypatch.setattr(jd_fetch.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", port))])
    out = jd.extract_jd(_row(cfg), cfg)
    assert out.needs_paste and out.text == jd.PLACEHOLDER
    assert out.reason == "The posting could not be fetched"


def test_board_failure_falls_back_to_the_page(cfg, monkeypatch, calls):
    def boom(url, **kw):
        raise RuntimeError("down")

    monkeypatch.setattr(gh_mod, "get_json", boom)
    calls.page = _ld()
    out = jd.extract_jd(_row(cfg, GH_URL), cfg)
    assert out.source == "link:json-ld" and calls.seen == [GH_URL]


def test_success_is_cached_and_not_fetched_twice(cfg, calls):
    calls.page = _ld()
    first = jd.extract_jd(_row(cfg), cfg)
    assert _cached(cfg) == first.text
    calls.page = "changed"
    second = jd.extract_jd(_row(cfg), cfg)
    assert second.text == first.text and len(calls.seen) == 1


def test_pasted_text_wins_over_fetch(cfg, calls):
    row = _row(cfg)
    assert jd.store_pasted(cfg, row, "My own text")
    conn = jw_db.read_conn(cfg.db_path)
    row = jw_db.get_job(conn, "simplify", "wurl", "s1")
    conn.close()
    assert jd.extract_jd(row, cfg).text == "My own text" and calls.seen == []


@pytest.mark.parametrize("url", ["http://localhost/x", "http://192.168.1.5/x", "file:///etc/passwd", "ftp://a/b"])
def test_unsafe_links_are_not_fetched(cfg, calls, url):
    out = jd.extract_jd(_row(cfg, url), cfg)
    assert out.needs_paste and calls.seen == []


def test_listing_does_not_fetch(cfg, calls):
    # the Jobs list asks has_description for every row: it must never open a link
    assert jd.has_description(_row(cfg)) is None
    assert calls.seen == []


@pytest.mark.parametrize("a,b,same", [
    ("Wurl", "wurl", True), ("Wurl", "Wurl, Inc.", True), ("Palantir Technologies", "palantir", True),
    ("Wurl", "Zynga", False), ("Acme", "Acne Labs", False),
])
def test_companies_match(a, b, same):
    assert jd_fetch.companies_match(a, b) is same


@pytest.mark.parametrize("a,b,same", [
    ("Data Engineer Intern", "Data Engineering Intern, Summer 2027", True),
    ("SWE Intern", "Software Engineer Intern", True),
    ("Data Engineer Intern", "Technical Art Intern", False),
])
def test_titles_match(a, b, same):
    assert jd_fetch.titles_match(a, b) is same


def test_host_resolving_to_a_private_address_is_blocked(monkeypatch):
    monkeypatch.setattr(jd_fetch.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("10.0.0.7", port))])
    assert jd_fetch._blocked_host("https://jobs.example.com/x")


def test_redirect_to_a_private_address_is_refused(monkeypatch):
    import urllib.error
    import urllib.request
    monkeypatch.setattr(jd_fetch.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("127.0.0.1", port))])
    handler = jd_fetch._CheckedRedirect()
    req = urllib.request.Request("https://jobs.example.com/x")
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(req, None, 302, "Found", {}, "http://internal.example/")
