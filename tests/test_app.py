"""End-to-end checks against the JSON API + SPA serving.

These replace the old server-rendered HTML assertions: the routes now return
JSON (and `/` serves the built SPA), so the checks target `/api/*`. The
behavior being verified — job listing, user_status writes, the Tailor pipeline,
and intake creation — is identical to before.
"""

from pathlib import Path

import pytest

from jobarr import db
from tests.conftest import insert_job


def test_api_jobs_lists_job(app):
    r = app.test_client().get("/api/jobs?within=all")
    assert r.status_code == 200
    data = r.get_json()
    assert data["total"] == 1 and data["shown"] == 1
    row = data["rows"][0]
    assert row["title"] == "SWE Intern" and row["company_name"] == "Acme"
    # raw blob is never leaked to the client.
    assert "raw" not in row
    assert "badges" in row


def test_api_jobs_badges_from_filters_yml(app, cfg):
    # include_title: intern -> skill-match; exclude_title: unpaid -> not present.
    Path(cfg.filters_path).write_text(
        "include_title:\n  - intern\nexclude_location:\n  - metropolis\n",
        encoding="utf-8",
    )
    r = app.test_client().get("/api/jobs?within=all")
    row = r.get_json()["rows"][0]
    assert row["badges"]["skill_match"] == ["intern"]
    # "Metropolis" location trips the red-flag with the matched phrase.
    assert row["badges"]["red_flags"] == [{"field": "location", "phrase": "metropolis"}]


def test_api_jobs_hide_red(app, cfg):
    Path(cfg.filters_path).write_text(
        "exclude_location:\n  - metropolis\n", encoding="utf-8"
    )
    r = app.test_client().get("/api/jobs?within=all&hide_red=1")
    data = r.get_json()
    assert data["shown"] == 0 and data["red_flagged"] == 1


def test_api_job_status_write(app, cfg):
    c = app.test_client()
    r = c.post(
        "/api/jobs/status",
        json={"ats": "greenhouse", "company": "acme", "job_id": "1", "value": "applied"},
    )
    assert r.status_code == 200 and r.get_json()["ok"] is True
    conn = db.read_conn(cfg.db_path)
    assert db.get_job(conn, "greenhouse", "acme", "1")["user_status"] == "applied"
    conn.close()


def test_api_job_status_rejects_bad_value(app):
    r = app.test_client().post(
        "/api/jobs/status",
        json={"ats": "greenhouse", "company": "acme", "job_id": "1", "value": "bogus"},
    )
    assert r.status_code == 400 and r.get_json()["ok"] is False


def test_api_job_status_returns_previous_value(app):
    c = app.test_client()
    key = {"ats": "greenhouse", "company": "acme", "job_id": "1"}
    first = c.post("/api/jobs/status", json={**key, "value": "interested"}).get_json()
    assert first["previous"] == ""
    second = c.post("/api/jobs/status", json={**key, "value": "ignored"}).get_json()
    assert second["user_status"] == "ignored" and second["previous"] == "interested"
    # what Undo sends: the previous value goes back in
    third = c.post("/api/jobs/status", json={**key, "value": second["previous"]}).get_json()
    assert third["user_status"] == "interested" and third["previous"] == "ignored"


def test_api_job_status_previous_is_empty_for_unknown_job(app):
    r = app.test_client().post(
        "/api/jobs/status",
        json={"ats": "greenhouse", "company": "acme", "job_id": "no-such-job", "value": "ignored"},
    )
    if r.status_code == 200:
        assert r.get_json()["previous"] == ""


def test_api_tailor_creates_inbox_and_sets_interested(app, cfg):
    c = app.test_client()
    r = c.post("/api/tailor", json={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    assert r.status_code == 200
    data = r.get_json()
    assert data["ok"] is True and data["result"]["needs_paste"] is False
    files = list(Path(cfg.inbox_dir).glob("*.txt"))
    assert len(files) == 1
    text = files[0].read_text()
    assert "Hello world JD" in text and "<" not in text
    conn = db.read_conn(cfg.db_path)
    assert db.get_job(conn, "greenhouse", "acme", "1")["user_status"] == "interested"
    conn.close()


def test_api_tailor_missing_job(app):
    r = app.test_client().post(
        "/api/tailor", json={"ats": "greenhouse", "company": "acme", "job_id": "999"}
    )
    assert r.status_code == 404 and r.get_json()["ok"] is False


def test_api_intake_post_creates_file(app, cfg):
    c = app.test_client()
    r = c.post(
        "/api/intake",
        json={"company": "Beta Corp", "title": "Data Eng", "url": "http://y",
              "description": "JD text here"},
    )
    assert r.status_code == 200 and r.get_json()["ok"] is True
    p = Path(cfg.inbox_dir) / "beta-corp-data-eng.txt"
    assert p.exists() and "JD text here" in p.read_text()


def test_api_intake_requires_company_and_title(app):
    r = app.test_client().post("/api/intake", json={"company": "", "title": ""})
    assert r.status_code == 400
    data = r.get_json()
    assert data["ok"] is False and data["fields"]["company"] and data["fields"]["title"]


def test_spa_shell_served_when_unbuilt(app):
    # No dist/ in the test env → graceful placeholder, not a crash.
    r = app.test_client().get("/")
    assert r.status_code == 200
    assert b"Jobarr" in r.data


def test_unknown_api_path_is_json_404(app):
    r = app.test_client().get("/api/nope")
    assert r.status_code == 404 and r.get_json()["ok"] is False


def test_config_has_no_sources_without_the_adapter(app):
    data = app.test_client().get("/api/config").get_json()
    assert data["sources"] == [] and data["autopilot"] is False


def _demo_job(cfg, job_id="100", title="Data Intern"):
    import json
    insert_job(cfg, ats="demo", company="acme", company_name="Acme Corp", job_id=job_id,
               title=title, url=f"http://x/{job_id}",
               raw=json.dumps({"description": "JD", "demo": {"ref": f"REF-{job_id}",
                                                             "deadline": "2026-12-01"}}))


def test_jobs_rows_carry_autoapply_status(client_with_demo, cfg):
    from jobarr import autopilot, runs
    _demo_job(cfg)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.request_apply(conn, "demo", "100")
    finally:
        conn.close()
    rows = client_with_demo.get("/api/jobs?within=all&us=all").get_json()["rows"]
    demo = [r for r in rows if r["ats"] == "demo"]
    assert demo and demo[0]["autoapply"] == "pending"
    assert (demo[0]["source"], demo[0]["job_id"], demo[0]["company"], demo[0]["ref"],
            demo[0]["deadline"]) == ("demo", "100", "acme", "REF-100", "2026-12-01")


def test_src_filter_by_adapter_key_and_boards(client_with_demo, cfg):
    _demo_job(cfg)
    insert_job(cfg)  # greenhouse
    get = lambda src: client_with_demo.get(  # noqa: E731
        f"/api/jobs?within=all&us=all&src={src}").get_json()
    d = get("demo")
    assert d["state"]["src"] == "demo" and {r["ats"] for r in d["rows"]} == {"demo"}
    d = get("boards")
    assert {r["ats"] for r in d["rows"]} == {"greenhouse"}
    assert all(r["ref"] is None and r["deadline"] is None and r["autoapply"] is None
               for r in d["rows"])
    assert {r["ats"] for r in get("all")["rows"]} == {"demo", "greenhouse"}
    d = get("nope")  # not a loaded adapter: all
    assert d["state"]["src"] == "all" and len(d["rows"]) == 2
    assert d["state"]["src_all"] is True and d["state"]["src_selected"] == ["all"]


def test_src_filter_supports_multiple_sources(cfg):
    import json
    from jobarr.app import create_app
    from tests.conftest import with_adapter

    with_adapter(cfg, "alpha")
    both = with_adapter(cfg, "beta")
    for ats in ("alpha", "beta"):
        insert_job(cfg, ats=ats, company="acme", job_id="1", title="SWE Intern",
                   raw=json.dumps({"description": "JD"}))
    insert_job(cfg, ats="greenhouse", company="acme", job_id="2", title="SWE Intern")
    c = create_app(both).test_client()

    # two adapter keys at once
    d = c.get("/api/jobs?within=all&use_filters=0&us=all&src=alpha&src=beta").get_json()
    assert {r["ats"] for r in d["rows"]} == {"alpha", "beta"}
    assert d["state"]["src_selected"] == ["alpha", "beta"]
    assert d["state"]["src_all"] is False

    # adapter + boards
    d = c.get("/api/jobs?within=all&use_filters=0&us=all&src=alpha&src=boards").get_json()
    assert {r["ats"] for r in d["rows"]} == {"alpha", "greenhouse"}
    assert d["state"]["src_selected"] == ["alpha", "boards"]

    # unknown value alongside a valid one is ignored; "all" resets to everything
    d = c.get("/api/jobs?within=all&use_filters=0&us=all&src=beta&src=nope").get_json()
    assert {r["ats"] for r in d["rows"]} == {"beta"}
    assert d["state"]["src_selected"] == ["beta"]

    d = c.get("/api/jobs?within=all&use_filters=0&us=all&src=alpha&src=all").get_json()
    assert {r["ats"] for r in d["rows"]} == {"alpha", "beta", "greenhouse"}
    assert d["state"]["src_all"] is True


def test_filters_yml_applies_when_the_adapter_says_so(cfg):
    import json
    from jobarr.app import create_app
    from tests.conftest import with_adapter
    with_adapter(cfg, "picky", "uses_filters = True")
    both = with_adapter(cfg, "loose")
    for ats in ("picky", "loose"):
        insert_job(cfg, ats=ats, company="acme", job_id="1", title="SWE Intern",
                   raw=json.dumps({"description": "JD"}))
    insert_job(cfg)  # greenhouse: filters.yml applies, as always
    Path(cfg.filters_path).write_text("include_title:\n  - zzz-no-match\n", encoding="utf-8")
    c = create_app(both).test_client()
    data = c.get("/api/jobs?within=all&use_filters=1&us=all").get_json()
    assert {r["ats"] for r in data["rows"]} == {"loose"}


def _config(app):
    return app.test_client().get("/api/config").get_json()


def test_config_profile_complete_follows_the_saved_profile(app, with_profile):
    assert _config(app)["profile_complete"] is True


def test_config_profile_complete_is_false_without_a_profile(app):
    assert _config(app)["profile_complete"] is False


def test_config_footer_image_follows_the_file(app, cfg):
    from jobarr import profile
    assert _config(app)["footer_image"] is False
    path = profile.footer_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert _config(app)["footer_image"] is True


def test_config_feed_enabled_defaults_to_whether_the_feed_has_jobs(app, cfg):
    assert _config(app)["feed_enabled"] is True  # the fixture app has one job


def test_config_feed_enabled_is_false_for_an_empty_feed(cfg):
    from jobarr.app import create_app
    app = create_app(cfg)
    app.config["TESTING"] = True
    assert _config(app)["feed_enabled"] is False


def test_config_feed_enabled_saved_value_wins_and_matches_settings(app):
    c = app.test_client()
    for value in (False, True):
        assert c.put("/api/settings", json={"feed_enabled": value}).status_code == 200
        assert c.get("/api/config").get_json()["feed_enabled"] is value
        assert c.get("/api/settings").get_json()["feed_enabled"] is value


# ---------------------------------------------------------------- adapters

def test_app_loads_adapters(demo):
    from jobarr import plugins
    from jobarr.app import create_app
    app = create_app(demo)
    assert app.config["ADAPTERS"] is plugins.current()
    assert app.config["ADAPTERS"].keys() == ["demo"]


def test_config_lists_sources(demo):
    from jobarr.app import create_app
    c = _config(create_app(demo))
    assert c["sources"] == [{"key": "demo", "label": "Demo", "hints": {"ref_label": "reference"},
                             "autopilot": True}]
    assert c["autopilot"] is True and c["plugin_errors"] == []


def test_config_with_no_adapters(app):
    c = _config(app)
    assert c["sources"] == [] and c["autopilot"] is False and c["plugin_errors"] == []


def test_config_reports_plugin_errors(cfg, tmp_path):
    import dataclasses
    from jobarr.app import create_app
    root = tmp_path / "adapters"
    for name, body in (("broken", "raise RuntimeError('boom')"),
                       ("old", "class A:\n    api = 3\nPLUGIN = A()\n"),
                       ("half", "class A:\n    api = 1\n    key = 'half'\n    label = 'Half'\nPLUGIN = A()\n")):
        (root / name).mkdir(parents=True)
        (root / name / "__init__.py").write_text(body)
    c = _config(create_app(dataclasses.replace(cfg, adapters_dir=str(root))))
    assert c["sources"] == [] and c["autopilot"] is False
    assert c["plugin_errors"] == [
        {"name": "broken", "reason": "Import failed: RuntimeError: boom"},
        {"name": "half", "reason": "Needs plug-in API 1; this Jobarr supports 2."},
        {"name": "old", "reason": "Needs plug-in API 3; this Jobarr supports 2."},
    ]


def test_config_autopilot_is_false_when_no_source_autopilots(cfg, tmp_path):
    import dataclasses
    from jobarr.app import create_app
    d = tmp_path / "adapters" / "intake"
    d.mkdir(parents=True)
    (d / "__init__.py").write_text(
        "class A:\n    api = 2\n    key = 'intake'\n    label = 'Intake'\n    autopilot = False\n"
        "    hints = {'ref_label': 'ID'}\n    def ingest(self, p):\n        return p\nPLUGIN = A()\n")
    b = tmp_path / "adapters" / "board"
    b.mkdir()
    (b / "__init__.py").write_text(
        "class A:\n    api = 2\n    key = 'board'\n    label = 'Board'\n    autopilot = True\n"
        "    def fetch(self, t):\n        return []\nPLUGIN = A()\n")
    c = _config(create_app(dataclasses.replace(cfg, adapters_dir=str(tmp_path / "adapters"))))
    assert c["sources"] == [{"key": "intake", "label": "Intake", "hints": {"ref_label": "ID"},
                             "autopilot": False}]
    assert c["autopilot"] is False




# ---------------------------------------------------------------- boards
def _board_app(cfg, apply_key=None):
    from jobarr.app import create_app
    from tests.conftest import with_adapter
    if apply_key:
        cfg = with_adapter(cfg, apply_key)
    insert_job(cfg, ats="greenhouse", job_id="1", url="https://job-boards.greenhouse.io/a/jobs/1")
    insert_job(cfg, ats="simplify", job_id="2", url="https://jobs.lever.co/a/2")
    insert_job(cfg, ats="simplify", job_id="3", url="https://example.com/3")
    insert_job(cfg, ats="workday", job_id="4", url="https://a.wd1.myworkdayjobs.com/x")
    return create_app(cfg).test_client()


def _jobs(c, query=""):
    return c.get(f"/api/jobs?within=all&use_filters=0&us=all{query}").get_json()


def test_jobs_rows_carry_board(cfg):
    d = _jobs(_board_app(cfg))
    assert {r["job_id"]: r["board"] for r in d["rows"]} == {
        "1": "greenhouse", "2": "lever", "3": "other", "4": "workday"}
    assert d["state"]["board_all"] is True and d["state"]["board_selected"] == ["all"]
    assert d["state"]["ready"] is False


def test_board_filter(cfg):
    c = _board_app(cfg)
    ids = lambda q: {r["job_id"] for r in _jobs(c, q)["rows"]}  # noqa: E731
    assert ids("&board=lever") == {"2"}
    assert ids("&board=lever&board=workday") == {"2", "4"}
    assert ids("&board=lever&board=nope") == {"2"}
    assert ids("&board=nope") == {"1", "2", "3", "4"}
    assert ids("&board=all") == {"1", "2", "3", "4"}
    st = _jobs(c, "&board=lever&board=workday&board=nope")["state"]
    assert st["board_selected"] == ["lever", "workday"] and st["board_all"] is False
    assert _jobs(c, "&board=nope")["state"]["board_selected"] == ["all"]


def test_autopilot_ready_needs_an_apply_plugin_for_the_board(cfg):
    plain = _jobs(_board_app(cfg))
    assert not any(r["autopilot_ready"] for r in plain["rows"])


def test_autopilot_ready_and_ready_filter(tmp_path_factory, cfg):
    c = _board_app(cfg, apply_key="greenhouse")
    d = _jobs(c)
    ready = {r["job_id"]: r["autopilot_ready"] for r in d["rows"]}
    assert ready == {"1": True, "2": False, "3": False, "4": False}
    d = _jobs(c, "&ready=1")
    assert {r["job_id"] for r in d["rows"]} == {"1"} and d["state"]["ready"] is True
    assert _jobs(c, "&ready=1&board=lever")["rows"] == []
