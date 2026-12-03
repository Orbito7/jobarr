"""The five built-in boards as plug-ins: detect, job text, the feed CLI, the packages list."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from jobarr import jd, plugins
from jobarr.feed import __main__ as cli
from jobarr.plugin_api import Job
from jobarr.plugins import greenhouse, workday

ROOT = Path(__file__).resolve().parents[1]


def test_the_five_boards_are_built_in(builtins):
    assert builtins.keys() == ["greenhouse", "lever", "ashby", "workday", "simplify"]
    assert [x.label for x in builtins.all()] == ["Greenhouse", "Lever", "Ashby", "Workday", "Simplify"]
    assert all(x.plugin.api == 2 and x.builtin for x in builtins.all())
    assert [x.key for x in builtins.boards()] == builtins.keys()
    assert builtins.get("simplify").plugin.needs_target is False
    assert not hasattr(builtins.get("simplify").plugin, "detect")


@pytest.mark.parametrize("url,target", [
    ("https://boards.greenhouse.io/stripe/jobs/123", ("greenhouse", "stripe")),
    ("https://jobs.lever.co/palantir/abc-123", ("lever", "palantir")),
    ("https://jobs.ashbyhq.com/ramp/xyz", ("ashby", "ramp")),
    ("https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers/job/x", ("workday", "td")),
    ("https://td.wd3.myworkdayjobs.com/TD_Bank_Careers", ("workday", "td")),
    ("https://boards.greenhouse.io/embed/job_app?for=acme&token=1", ("greenhouse", "acme")),
    ("https://example.com/careers", None),
])
def test_detect(builtins, url, target):
    found = [(x.key, x.plugin.detect(url)) for x in builtins.boards() if hasattr(x.plugin, "detect")]
    found = [(k, t) for k, t in found if t]
    if target is None:
        assert found == []
    else:
        assert [(k, t["key"]) for k, t in found] == [target]
        assert found[0][1]["name"] == target[1]


def test_detect_targets(builtins):
    assert builtins.get("greenhouse").plugin.detect("https://boards.greenhouse.io/stripe/jobs/1") == {
        "key": "stripe", "name": "stripe", "slug": "stripe"}
    assert builtins.get("workday").plugin.detect(
        "https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers/job/x") == {
        "key": "td", "name": "td", "tenant": "td", "wd": "wd3", "site": "TD_Bank_Careers"}
    assert greenhouse.detect("https://boards.greenhouse.io/embed") is None


def test_built_ins_import_without_flask_or_the_feed():
    import subprocess
    import sys
    code = ('import sys\nsys.modules["jobarr.feed"] = None\nsys.modules["flask"] = None\n'
            'from jobarr import plugins\nclass C: adapters_dir = ""; adapters = {}; raw = {}\n'
            'reg = plugins.load(C())\nassert reg.keys() == list(plugins.BUILTIN) and not reg.errors, reg.errors\n')
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_packages_list_matches_the_folders():
    import tomllib
    listed = set(tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["packages"])
    found = set()
    for top in ("jobarr", "jobhub", "jobwatch"):
        for init in (ROOT / top).rglob("__init__.py"):
            rel = init.parent.relative_to(ROOT)
            if any(part in ("__pycache__", "frontend", "node_modules") for part in rel.parts):
                continue
            found.add(".".join(rel.parts))
    assert listed == found


# --- job text -------------------------------------------------------------------------------

def _wd_job(raw):
    return {"ats": "workday", "company": "nvidia", "job_id": "1", "raw": raw}


WD_TARGET = {"key": "nvidia", "name": "NVIDIA", "tenant": "nvidia", "wd": "wd5", "site": "Site"}


def test_job_text_offline_never_fetches(monkeypatch):
    def no_http(*a, **k):
        raise AssertionError("fetched")

    monkeypatch.setattr(workday, "get_json", no_http)
    monkeypatch.setattr(workday, "post_json", no_http)
    text = workday.job_text
    assert text(_wd_job({"externalPath": "/job/x"}), WD_TARGET, offline=True) is None
    assert text(_wd_job({}), WD_TARGET, offline=True) == ""
    assert text(_wd_job({"externalPath": "/job/x", "description": " Cached "}), None, offline=True) == "Cached"
    assert text(_wd_job({"externalPath": "/job/x"}), None) == ""        # no target: nothing to fetch with


def test_workday_job_text_fetches_when_online(monkeypatch):
    monkeypatch.setattr(workday, "get_json", lambda url, **kw: {
        "jobPostingInfo": {"jobDescription": "<p>Build <b>things</b></p>"}})
    out = workday.job_text(_wd_job({"externalPath": "/job/x"}), WD_TARGET)
    assert "Build" in out and "<" not in out


def test_the_other_boards_job_text(builtins):
    text = lambda key, raw, **k: builtins.get(key).plugin.job_text({"raw": raw}, None, **k)  # noqa: E731
    assert text("greenhouse", {"content": "&lt;p&gt;Hi &amp;amp; bye&lt;/p&gt;"}) == "Hi & bye"
    assert text("greenhouse", {}) == ""
    assert text("lever", {"descriptionPlain": " Plain "}) == "Plain"
    assert text("lever", {"description": "<p>Html</p>"}) == "Html"
    assert text("ashby", {"descriptionHtml": "<p>Html</p>"}) == "Html"
    assert text("simplify", {"description": "x"}) == ""


def _row(raw, ats="workday"):
    return {"ats": ats, "company": "nvidia", "job_id": "1", "raw": json.dumps(raw)}


def test_has_description_maps_job_text(builtins):
    assert jd.has_description(_row({"externalPath": "/x"})) is None
    assert jd.has_description(_row({})) is False
    assert jd.has_description(_row({"description": "d"})) is True
    assert jd.has_description(_row({"jobarr_text": "cached"})) is True
    assert jd.has_description(_row({"x": 1}, ats="simplify")) is False


def test_source_without_a_plugin_uses_the_generic_guess():
    assert jd.has_description(_row({"descriptionPlain": "text"}, ats="mystery")) is True
    assert jd.has_description(_row({}, ats="mystery")) is False


def test_extract_jd_caches_fetched_text_once(cfg, builtins, monkeypatch):
    from jobarr.feed import db
    conn = db.connect(cfg.db_path)
    db.upsert_jobs(conn, [Job(ats="workday", company="nvidia", company_name="NVIDIA", job_id="1",
                              title="t", location="", url="u", posted_at="",
                              raw=json.dumps({"externalPath": "/job/x"}))])
    Path(cfg.companies_path).write_text(
        "companies:\n  - {name: NVIDIA, ats: workday, tenant: nvidia, wd: wd5, site: Site}\n")
    calls = []

    def fake(url, **kw):
        calls.append(url)
        return {"jobPostingInfo": {"jobDescription": "<p>The role</p>"}}

    monkeypatch.setattr(workday, "get_json", fake)
    for _ in range(2):
        row = conn.execute("SELECT * FROM jobs").fetchone()
        assert jd.extract_jd(row, cfg).text == "The role"
    assert len(calls) == 1
    assert json.loads(conn.execute("SELECT raw FROM jobs").fetchone()["raw"])["jobarr_text"] == "The role"
    assert jd.has_description(conn.execute("SELECT * FROM jobs").fetchone()) is True


def test_extract_jd_with_no_target_gives_the_placeholder(cfg, builtins, monkeypatch):
    monkeypatch.setattr(workday, "get_json", lambda *a, **k: pytest.fail("fetched"))
    out = jd.extract_jd(_row({"externalPath": "/job/x"}), cfg)
    assert out.needs_paste and out.text == jd.PLACEHOLDER


# --- the feed CLI ---------------------------------------------------------------------------

def _job(i):
    return Job(ats="x", company="x", company_name="X", job_id=str(i), title=f"Title {i}",
               location="Toronto", url="u", posted_at="", raw="{}")


def test_cli_check_with_a_link(capsys, monkeypatch, builtins):
    monkeypatch.setattr(greenhouse.PLUGIN, "fetch", lambda target: [_job(1), _job(2)])
    args = cli.build_parser().parse_args(["check", "greenhouse", "https://boards.greenhouse.io/stripe/jobs/1"])
    assert cli.cmd_check(args) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "greenhouse/stripe: 2 jobs"
    assert "Title 1" in out


def test_cli_check_with_a_link_that_is_no_board(capsys, builtins):
    args = cli.build_parser().parse_args(["check", "lever", "https://example.com/x"])
    assert cli.cmd_check(args) == 1
    assert capsys.readouterr().out.strip() == "error: lever found no board in that link"


def test_cli_check_a_standalone_plugin_needs_no_link(capsys, monkeypatch, builtins, tmp_path):
    from jobarr.plugins import simplify
    seen = []
    monkeypatch.setattr(simplify.PLUGIN, "fetch", lambda target: seen.append(target) or [_job(1)])
    (tmp_path / "settings.yml").write_text("simplify_urls: [http://a.invalid/l.json]\n")
    args = cli.build_parser().parse_args(["--settings", str(tmp_path / "settings.yml"), "check", "simplify"])
    assert cli.cmd_check(args) == 0
    assert capsys.readouterr().out.splitlines()[0] == "simplify: 1 jobs"
    assert seen[0]["urls"] == ["http://a.invalid/l.json"]


def test_cli_check_unknown_plugin(capsys, builtins):
    args = cli.build_parser().parse_args(["check", "nosuch"])
    assert cli.cmd_check(args) == 2
    assert "unknown plug-in" in capsys.readouterr().out


def test_cli_prog_name_and_jobarr_entry(capsys):
    assert cli.build_parser().prog == "jobarr feed"
    from jobarr import cli as top
    with pytest.raises(SystemExit) as e:
        top.main(["feed", "-h"])
    assert e.value.code == 0
    assert "jobarr feed" in capsys.readouterr().out


def test_no_import_of_the_old_fetchers_remains():
    bad = re.compile(r"feed\.fetchers|from \.fetchers|from \.\.fetchers")
    for path in [*(ROOT / "jobarr").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]:
        if path.name == "test_builtin_plugins.py":
            continue
        assert not bad.search(path.read_text()), path
    assert not (ROOT / "jobarr" / "feed" / "fetchers").exists()


def _feed_files(tmp_path, companies="companies: []\n"):
    (tmp_path / "settings.yml").write_text(f"db_path: {tmp_path / 't.db'}\n")
    (tmp_path / "companies.yml").write_text(companies)
    return ["--settings", str(tmp_path / "settings.yml"), "--companies", str(tmp_path / "companies.yml"),
            "--filters", str(tmp_path / "none.yml")]


def test_cli_export_fetches_a_workday_description_through_the_plugin(tmp_path, monkeypatch, builtins):
    from jobarr.feed import db
    base = _feed_files(tmp_path, "companies:\n  - {name: NVIDIA, ats: workday, tenant: nvidia, wd: wd5, site: Site}\n")
    conn = db.connect(str(tmp_path / "t.db"))
    db.upsert_jobs(conn, [Job(ats="workday", company="nvidia", company_name="NVIDIA", job_id="1",
                              title="t", location="", url="u", posted_at="",
                              raw=json.dumps({"externalPath": "/job/x"}))])
    conn.close()
    monkeypatch.setattr(workday, "get_json", lambda url, **kw: {"jobPostingInfo": {"jobDescription": "<p>Full text</p>"}})
    out = tmp_path / "out.json"
    assert cli.main([*base, "export", "--all", "--out", str(out)]) == 0
    assert json.loads(out.read_text())[0]["description"] == "Full text"


def test_cli_discover_lists_unknown_boards_from_stored_jobs(tmp_path, monkeypatch, builtins, capsys):
    from jobarr.feed import db
    base = _feed_files(tmp_path, "companies:\n  - {name: Stripe, ats: greenhouse, slug: stripe}\n")
    conn = db.connect(str(tmp_path / "t.db"))
    db.upsert_jobs(conn, [
        Job(ats="simplify", company="a", company_name="A", job_id="1", title="t", location="",
            url="https://boards.greenhouse.io/stripe/jobs/1", posted_at="", raw="{}"),
        Job(ats="simplify", company="b", company_name="B", job_id="2", title="t", location="",
            url="https://jobs.lever.co/palantir/x", posted_at="", raw="{}")])
    conn.close()
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    from jobarr.plugins import lever
    monkeypatch.setattr(lever.PLUGIN, "fetch", lambda target: [_job(1), _job(2), _job(3)])
    assert cli.main([*base, "discover"]) == 0
    out = capsys.readouterr().out
    assert "found 1 new candidate" in out and "lever: 1 verified, 0 failed" in out
    assert "{slug: palantir, name: Palantir, ats: lever}" in (tmp_path / "discovered.yml").read_text()


def test_cli_discover_verifies_a_candidate_with_one_page(tmp_path, monkeypatch, builtins, capsys):
    from jobarr.feed import db
    base = _feed_files(tmp_path, "companies: []\n")
    conn = db.connect(str(tmp_path / "t.db"))
    db.upsert_jobs(conn, [
        Job(ats="simplify", company="a", company_name="A", job_id="1", title="t", location="",
            url="https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers/job/x", posted_at="", raw="{}")])
    conn.close()
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    offsets = []

    def page(payload):
        offsets.append(payload["offset"])
        return {"total": 400, "jobPostings": [
            {"title": "t", "externalPath": f"/p{i}", "bulletFields": [f"JR{i}"]} for i in range(20)]}

    real_fetch = workday.fetch
    monkeypatch.setattr(workday.PLUGIN, "fetch",
                        lambda target: real_fetch(target, page_fetcher=page, sleep=lambda s: None))
    assert cli.main([*base, "discover"]) == 0
    assert offsets == [0]
    assert "workday: 1 verified, 0 failed" in capsys.readouterr().out
    text = (tmp_path / "discovered.yml").read_text()
    assert "tenant: td" in text and "first_page_only" not in text


def test_the_real_app_with_the_real_built_ins(cfg, monkeypatch, builtins):
    from jobarr.app import create_app
    monkeypatch.setenv("JOBHUB_EXTENSION_KEY", "k")
    application = create_app(cfg)
    application.config["TESTING"] = True
    c = application.test_client()
    conf = c.get("/api/config").get_json()
    assert [(p["key"], p["builtin"]) for p in conf["plugins"]] == [
        ("greenhouse", True), ("lever", True), ("ashby", True), ("workday", True), ("simplify", True)]
    assert c.get("/api/jobs").status_code == 200
    ping = c.get("/api/ext/ping", headers={"Authorization": "Bearer k"}).get_json()
    assert ping["sources"] == []
