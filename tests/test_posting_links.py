from __future__ import annotations

import pytest

from jobarr import posting_links
from tests.conftest import insert_job


@pytest.mark.parametrize("value,expected", [
    (" https://x/y ", "https://x/y"), ("http://x", "http://x"),
    ("12345", None), ("", None), (None, None), ("javascript:alert(1)", None),
])
def test_http_url(value, expected):
    assert posting_links.http_url(value) == expected


def _inbox(cfg, name, url):
    p = f"{cfg.inbox_dir}/{name}.txt"
    open(p, "w", encoding="utf-8").write(
        f"# jobhub intake\n# company: A\n# title: T\n# url: {url}\n\nJD\n")
    return f"jobs/inbox/{name}.txt"


def test_feed_job_uses_jobwatch_url(cfg):
    insert_job(cfg, url="https://boards.example/1")
    row = {"id": 1, "job_ats": "greenhouse", "job_company": "acme", "job_id": "1"}
    assert posting_links.run_urls(cfg, [row]) == {1: "https://boards.example/1"}


def test_adapter_job_has_no_link(cfg, demo):
    from jobarr import plugins
    insert_job(cfg, ats="demo", company="c", job_id="9", url="https://x/9")
    row = {"id": 2, "job_ats": "demo", "job_company": "c", "job_id": "9"}
    plugins.load(demo)
    assert posting_links.run_urls(cfg, [row]) == {2: None}
    plugins.reset()  # no adapter loaded: an ordinary stored job
    assert posting_links.run_urls(cfg, [row]) == {2: "https://x/9"}


def test_pasted_job_reads_header(cfg):
    rows = [
        {"id": 3, "job_ats": None, "inbox_relpath": _inbox(cfg, "a", "https://jobs.example/1")},
        {"id": 4, "job_ats": None, "inbox_relpath": _inbox(cfg, "b", "(none)")},
        {"id": 5, "job_ats": None, "inbox_relpath": "jobs/inbox/missing.txt"},
    ]
    assert posting_links.run_urls(cfg, rows) == {3: "https://jobs.example/1", 4: None, 5: None}


def test_missing_jobwatch_db_gives_none(cfg):
    import os
    os.remove(cfg.db_path)
    for ext in ("-wal", "-shm"):
        if os.path.exists(cfg.db_path + ext):
            os.remove(cfg.db_path + ext)
    cfg.db_path = cfg.db_path + ".gone"
    row = {"id": 1, "job_ats": "greenhouse", "job_company": "acme", "job_id": "1"}
    assert posting_links.run_urls(cfg, [row]) == {1: None}
