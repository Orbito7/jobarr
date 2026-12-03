from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from jobarr.config import REPO_ROOT, load_config


def test_load_config_runs_section(tmp_path):
    src = (Path(__file__).resolve().parents[1] / "config.yml").read_text()
    head = src.split("\njobarr:")[0]
    p = tmp_path / "c.yml"
    p.write_text(head + "\njobarr: {runs_db: x, runs_dir: y}\n")
    cfg = load_config(p)
    assert cfg.runs.runs_db == "x" and cfg.runs.runs_dir == "y"
    assert cfg.runs.run_timeout_minutes == 15
    assert cfg.runs.model == "sonnet"


def test_run_model_setting(tmp_path):
    src = (Path(__file__).resolve().parents[1] / "config.yml").read_text()
    head = src.split("\njobarr:")[0]
    p = tmp_path / "c.yml"
    for value, want in (("opus", "opus"), ("''", "")):
        p.write_text(head + f"\njobarr: {{runs_db: x, runs_dir: y, run_model: {value}}}\n")
        assert load_config(p).runs.model == want


def test_config_has_no_adapter_section_of_its_own(tmp_path):
    """An adapter's settings are its own: core reads no site's section, and a top-level one
    (the adapter's fallback) still loads and stays in `raw` for the adapter."""
    import dataclasses
    from jobarr.config import Config
    assert {f.name for f in dataclasses.fields(Config)} == {
        "adapters", "adapters_dir", "backups_dir", "companies_path", "db_path", "filters_path",
        "inbox_dir", "jobs_page", "log_path", "raw", "repo_launch", "repo_path", "runs",
        "tracker", "tracker_csv"}
    data = yaml.safe_load((REPO_ROOT / "config.yml").read_text())
    data["board"] = {"enabled": True, "base_url": "https://board.example"}
    p = tmp_path / "c.yml"
    p.write_text(yaml.safe_dump(data))
    assert load_config(p).raw["board"]["base_url"] == "https://board.example"


def _write_sections(tmp_path, **sections):
    """Write config.yml's data with its workflow/jobhunt section replaced by `sections`."""
    data = yaml.safe_load((REPO_ROOT / "config.yml").read_text())
    data.pop("workflow", None)
    data.pop("jobhunt", None)
    for name, keys in sections.items():
        data[name] = {"apply_command": "/apply {relpath}", **keys}  # retired key: must still load
    p = tmp_path / "c.yml"
    p.write_text(yaml.safe_dump(data))
    return p


def test_workflow_section_is_read(tmp_path):
    cfg = load_config(_write_sections(
        tmp_path, workflow={"repo_path": "/w", "inbox_dir": "/w/jobs/inbox"}))
    assert cfg.repo_path == "/w" and cfg.inbox_dir == "/w/jobs/inbox"


def test_old_jobhunt_section_still_loads(tmp_path):
    cfg = load_config(_write_sections(
        tmp_path, jobhunt={"repo_path": "/jobHunt", "inbox_dir": "/jobHunt/jobs/inbox"}))
    assert cfg.repo_path == "/jobHunt"


def test_workflow_wins_over_jobhunt(tmp_path):
    path = _write_sections(
        tmp_path,
        workflow={"repo_path": "/w", "inbox_dir": "/w/jobs/inbox"},
        jobhunt={"repo_path": "/jobHunt", "inbox_dir": "/jobHunt/jobs/inbox"},
    )
    assert load_config(path).repo_path == "/w"


def test_neither_section_names_workflow_in_the_error(tmp_path):
    with pytest.raises(KeyError, match="workflow.repo_path"):
        load_config(_write_sections(tmp_path))


def test_shipped_config_matches_the_image_layout():
    cfg = load_config(REPO_ROOT / "config.yml")
    assert cfg.repo_path == "/workflow"
    assert cfg.inbox_dir == "/workflow/jobs/inbox"
    assert cfg.db_path == "/data/jobs.db"
    assert cfg.filters_path == "/config/filters.yml"
    assert cfg.runs.runs_db == "/data/jobarr.db"


def _with_chips(tmp_path, chips):
    data = yaml.safe_load((REPO_ROOT / "config.yml").read_text())
    if chips is None:
        data["jobs_page"].pop("location_chips", None)
    else:
        data["jobs_page"]["location_chips"] = chips
    p = tmp_path / "c.yml"
    p.write_text(yaml.safe_dump(data))
    return load_config(p)


def test_location_chips_come_from_config(tmp_path):
    assert _with_chips(tmp_path, ["Oslo", "Remote"]).jobs_page.location_chips == ["Oslo", "Remote"]


def test_location_chips_default_is_neutral(tmp_path):
    assert _with_chips(tmp_path, None).jobs_page.location_chips == [
        "New York", "London", "Remote", "US", "UK"]


def test_api_config_serves_the_configured_chips(cfg):
    from jobarr.app import create_app
    cfg.jobs_page.location_chips = ["Oslo", "Remote"]
    data = create_app(cfg).test_client().get("/api/config").get_json()
    assert data["location_chips"] == ["Oslo", "Remote"]


# ---- section and file names: jobarr:/feed: first, jobhub:/jobwatch: still read ----

# config.yml as it was before the rename (the shape a live server's own file still has).
OLD_CONFIG = """\
jobwatch:
  db_path: /data/jobwatch.db
  filters_path: /config/filters.yml
  companies_path: /config/companies.yml
workflow:
  repo_path: /workflow
  inbox_dir: /workflow/jobs/inbox
  repo_launch: "cd /workflow && claude"
jobs_page:
  default_status: active
  default_user_status: [untouched, interested]
  default_within_days: 30
  default_use_filters_yml: true
  user_status_values: ['', interested, applied, ignored]
jobhub:
  runs_db: /data/jobhub.db
  runs_dir: /data/runs
  run_timeout_minutes: 7
  run_model: opus
  concurrency: 3
  resume_dir: /data/resume
  resume_backup_remote: git@x:y/z.git
adapters_dir: /adapters
"""


def _cfg_from(tmp_path, data):
    p = tmp_path / "c.yml"
    p.write_text(yaml.safe_dump(data) if isinstance(data, dict) else data)
    return load_config(p)


def test_config_with_only_old_sections_loads_as_before(tmp_path):
    cfg = _cfg_from(tmp_path, OLD_CONFIG)
    assert cfg.db_path == "/data/jobwatch.db"
    assert cfg.filters_path == "/config/filters.yml"
    assert cfg.companies_path == "/config/companies.yml"
    assert cfg.runs.runs_db == "/data/jobhub.db"
    assert cfg.runs.runs_dir == "/data/runs"
    assert (cfg.runs.run_timeout_minutes, cfg.runs.model, cfg.runs.concurrency) == (7, "opus", 3)
    assert cfg.runs.resume_dir == "/data/resume"
    assert cfg.runs.backup_remote == "git@x:y/z.git"


def test_new_sections_win_over_old(tmp_path):
    data = yaml.safe_load(OLD_CONFIG)
    data["feed"] = {"db_path": "/n/jobs.db", "filters_path": "/n/f.yml", "companies_path": "/n/c.yml"}
    data["jobarr"] = {"runs_db": "/n/jobarr.db", "runs_dir": "/n/runs", "run_model": "haiku"}
    cfg = _cfg_from(tmp_path, data)
    assert (cfg.db_path, cfg.filters_path, cfg.companies_path) == ("/n/jobs.db", "/n/f.yml", "/n/c.yml")
    assert (cfg.runs.runs_db, cfg.runs.runs_dir, cfg.runs.model) == ("/n/jobarr.db", "/n/runs", "haiku")
    # the new section replaces the old one whole: no key is borrowed from it
    assert cfg.runs.concurrency == 2 and cfg.runs.run_timeout_minutes == 15


def test_missing_section_error_names_the_new_section(tmp_path):
    data = yaml.safe_load(OLD_CONFIG)
    del data["jobhub"]
    with pytest.raises(KeyError, match="jobarr.runs_db"):
        _cfg_from(tmp_path, data)


def test_existing_old_db_files_are_used_when_config_names_new_ones(tmp_path):
    (tmp_path / "jobhub.db").write_bytes(b"x")
    (tmp_path / "jobwatch.db").write_bytes(b"x")
    data = yaml.safe_load(OLD_CONFIG)
    data["jobwatch"]["db_path"] = str(tmp_path / "jobs.db")
    data["jobhub"]["runs_db"] = str(tmp_path / "jobarr.db")
    cfg = _cfg_from(tmp_path, data)
    assert cfg.db_path == str(tmp_path / "jobwatch.db")
    assert cfg.runs.runs_db == str(tmp_path / "jobhub.db")
    assert not (tmp_path / "jobs.db").exists() and not (tmp_path / "jobarr.db").exists()


def test_explicit_old_db_names_that_exist_are_kept(tmp_path):
    (tmp_path / "jobhub.db").write_bytes(b"x")
    (tmp_path / "jobwatch.db").write_bytes(b"x")
    (tmp_path / "jobarr.db").write_bytes(b"x")
    data = yaml.safe_load(OLD_CONFIG)
    data["jobwatch"]["db_path"] = str(tmp_path / "jobwatch.db")
    data["jobhub"]["runs_db"] = str(tmp_path / "jobhub.db")
    cfg = _cfg_from(tmp_path, data)
    assert cfg.db_path == str(tmp_path / "jobwatch.db") and cfg.runs.runs_db == str(tmp_path / "jobhub.db")


def test_shipped_config_uses_the_new_names():
    data = yaml.safe_load((REPO_ROOT / "config.yml").read_text())
    assert "jobarr" in data and "feed" in data
    assert "jobhub" not in data and "jobwatch" not in data
    cfg = load_config(REPO_ROOT / "config.yml")
    assert cfg.db_path == "/data/jobs.db" and cfg.runs.runs_db == "/data/jobarr.db"


def test_core_sections_include_the_new_names():
    from jobarr.plugins import CORE_SECTIONS
    assert {"jobarr", "feed", "jobhub", "jobwatch"} <= set(CORE_SECTIONS)
