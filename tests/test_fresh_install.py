"""A data folder that has never been used: the app starts and answers.

Mirrors what scripts/setup.sh leaves behind (config/ with the three example
files and empty folders) and loads it through the real load_config/create_app.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from jobarr.app import create_app
from jobarr.config import load_config

EXAMPLES = Path(__file__).resolve().parents[1] / "deploy" / "examples"

CONFIG_TEMPLATE = """\
jobwatch:
  db_path: {root}/data/jobwatch.db
  filters_path: {root}/config/filters.yml
  companies_path: {root}/config/companies.yml
workflow:
  repo_path: {root}/workspace
  inbox_dir: {root}/workspace/jobs/inbox
  repo_launch: "cd {root}/workspace && claude"
jobs_page:
  default_status: active
  default_user_status: [untouched, interested]
  default_within_days: 30
  default_use_filters_yml: true
  user_status_values: ['', interested, applied, ignored]
jobhub:
  runs_db: {root}/data/jobhub.db
  runs_dir: {root}/data/runs
  run_timeout_minutes: 15
  run_model: sonnet
  concurrency: 2
"""


def _start(cfg_file):
    app = create_app(load_config(cfg_file))
    app.config["TESTING"] = True
    client = app.test_client()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    return client


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    monkeypatch.setenv("JOBHUB_SECRET", "s" * 64)
    monkeypatch.setenv("JOBHUB_LOG", str(tmp_path / "logs" / "jobhub.log"))
    monkeypatch.setenv("JOBHUB_BACKUPS", str(tmp_path / "backups"))
    for d in ("data", "config", "workspace/out", "workspace/jobs/inbox", "logs"):
        (tmp_path / d).mkdir(parents=True)
    for f in ("filters", "companies", "settings"):
        shutil.copy(EXAMPLES / f"{f}.yml", tmp_path / "config" / f"{f}.yml")
    cfg_file = tmp_path / "config.yml"
    cfg_file.write_text(CONFIG_TEMPLATE.format(root=tmp_path))
    assert not list((tmp_path / "data").iterdir())
    return SimpleNamespace(root=tmp_path, cfg_file=cfg_file, client=_start(cfg_file))


def _check_all(client, root, expected_files):
    assert client.get("/api/session").status_code == 200
    r = client.get("/api/jobs")
    assert r.status_code == 200 and r.get_json()["rows"] == []
    assert client.get("/api/home").status_code == 200
    assert client.get("/api/runs").status_code == 200
    r = client.post(
        "/api/intake",
        json={"company": "Beta Corp", "title": "Data Eng", "url": "http://y",
              "description": "JD text here"},
    )
    assert r.status_code == 200
    inbox = root / "workspace" / "jobs" / "inbox"
    assert len(list(inbox.glob("*.txt"))) == expected_files


def test_app_starts_on_an_empty_data_folder(fresh):
    assert fresh.client.get("/api/session").status_code == 200


def test_jobs_list_is_empty_not_an_error(fresh):
    r = fresh.client.get("/api/jobs")
    assert r.status_code == 200 and r.get_json()["rows"] == []


def test_home_and_runs_answer(fresh):
    assert fresh.client.get("/api/home").status_code == 200
    assert fresh.client.get("/api/runs").status_code == 200


def test_home_setup_shows_the_resume_step_open_and_paste_waits_for_it(fresh):
    steps = fresh.client.get("/api/setup").get_json()["steps"]
    assert [(s["key"], s["done"]) for s in steps] == [
        ("claude", True), ("resume", False), ("try", False)]
    r = fresh.client.post("/api/runs", json={"intake": {
        "company": "Beta Corp", "title": "Data Eng", "description": "JD text here"}})
    assert r.status_code == 409
    assert r.get_json()["error"] == "Add your resume and details first (see Home)."
    assert not list((fresh.root / "workspace" / "jobs" / "inbox").glob("*.txt"))


def _set_up(fresh):
    """The made-up person's Profile and resume in place (a user's own install)."""
    from jobarr import profile, resume_store, runs
    from tests.conftest import JORDAN, MASTER_TEX
    cfg = load_config(fresh.cfg_file)
    c = runs.connect(cfg.runs.runs_db)
    try:
        profile.save(c, JORDAN)
        resume_store.add_version(c, MASTER_TEX, source="import", note="",
                                 expected_live=resume_store.live_id(c))
    finally:
        c.close()


def test_paste_writes_into_the_workspace(fresh):
    _set_up(fresh)
    r = fresh.client.post(
        "/api/intake",
        json={"company": "Beta Corp", "title": "Data Eng", "url": "http://y",
              "description": "JD text here"},
    )
    assert r.status_code == 200
    assert len(list((fresh.root / "workspace" / "jobs" / "inbox").glob("*.txt"))) == 1


def test_a_second_start_on_the_same_folder_answers_too(fresh):
    _set_up(fresh)
    _check_all(fresh.client, fresh.root, 1)
    assert (fresh.root / "data" / "jobhub.db").exists()
    second = _start(fresh.cfg_file)
    # the second paste below uses a different company, so it gets its own file
    # and the inbox count of two at the end is exact
    assert second.get("/api/session").status_code == 200
    r = second.get("/api/jobs")
    assert r.status_code == 200 and r.get_json()["rows"] == []
    assert second.get("/api/home").status_code == 200
    assert second.get("/api/runs").status_code == 200
    r = second.post("/api/intake", json={"company": "Gamma", "title": "Dev",
                                         "description": "JD"})
    assert r.status_code == 200
    assert len(list((fresh.root / "workspace" / "jobs" / "inbox").glob("*.txt"))) == 2


def test_a_users_install_has_every_step_done_and_nothing_refused(fresh):
    _set_up(fresh)
    r = fresh.client.post("/api/runs", json={"intake": {
        "company": "Beta Corp", "title": "Data Eng", "description": "JD text here"}})
    assert r.status_code == 201, r.get_json()
    body = fresh.client.get("/api/setup").get_json()
    assert body["complete"] is True and all(s["done"] for s in body["steps"])
