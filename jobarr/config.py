"""Load Jobarr's config.yml. Every path the app touches comes from here so the
same code runs unchanged in Docker where paths differ."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import applications, env
from .paths import resolve_db


# Repo root = parent of the `jobarr` package directory.
PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config.yml"


@dataclass
class TrackerConfig:
    status_values: list[str]


@dataclass
class JobsPageConfig:
    default_status: str
    default_user_status: list[str]
    default_within_days: int
    default_use_filters_yml: bool
    user_status_values: list[str]
    # Quick location filters on the Jobs page; `jobs_page.location_chips` replaces them
    location_chips: list[str] = field(
        default_factory=lambda: ["New York", "London", "Remote", "US", "UK"])


@dataclass
class RunsConfig:
    runs_db: str
    runs_dir: str
    run_timeout_minutes: int = 15
    # Runs tailored at once until the Settings page saves a value (1-4)
    concurrency: int = 2
    # Claude model for headless runs ("" = the account's default)
    model: str = "sonnet"
    # Master resume artifacts (PDFs, page images, backup clone); "" = <runs_dir>/../resume
    resume_dir: str = ""
    # Private GitHub repo the worker pushes every resume version to ("" = no backup)
    backup_remote: str = ""


def _adapters_settings(d: Any) -> dict:
    if not isinstance(d, dict):
        return {}
    return {str(k): dict(v) for k, v in d.items() if isinstance(v, dict)}


@dataclass
class Config:
    # jobwatch
    db_path: str
    filters_path: str
    companies_path: str
    # workflow (the `workflow:` config section; `jobhunt:` is accepted too)
    repo_path: str
    tracker_csv: str
    inbox_dir: str
    repo_launch: str
    # nested
    tracker: TrackerConfig
    jobs_page: JobsPageConfig
    runs: RunsConfig
    # Jobarr-local
    backups_dir: str
    log_path: str
    raw: dict = field(default_factory=dict)
    # Adapters: the folder holding one package per adapter (a missing folder means
    # none), and each adapter's own settings keyed by its key (an adapter may also
    # read a top-level section named after its key, kept in `raw`).
    adapters_dir: str = "/adapters"
    adapters: dict = field(default_factory=dict)


def _req(d: dict, *keys: str) -> Any:
    cur: Any = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            raise KeyError(f"config.yml missing '{'.'.join(keys)}'")
        cur = cur[k]
    return cur


def _section(data: dict, new: str, old: str) -> dict:
    """The `new` section if the file has one, else the `old` one (a file from before the
    rename), else empty. The first one found is read whole; keys are not mixed."""
    for name in (new, old):
        if isinstance(data.get(name), dict):
            return data[name]
    return {}


def load_config(path: str | os.PathLike | None = None) -> Config:
    p = Path(path or env.get("CONFIG") or DEFAULT_CONFIG_PATH)
    with open(p) as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{p}: expected a YAML mapping at top level")

    # `workflow:` is the section; `jobhunt:` is the old name, still accepted.
    wf = data.get("workflow") if isinstance(data.get("workflow"), dict) else data.get("jobhunt")
    wf = {"workflow": wf if isinstance(wf, dict) else {}}

    jp = _req(data, "jobs_page")
    feed = {"feed": _section(data, "feed", "jobwatch")}   # `jobwatch:` is the old name
    app_sec = _section(data, "jobarr", "jobhub")          # `jobhub:` is the old name
    app = {"jobarr": app_sec}

    return Config(
        db_path=resolve_db(str(_req(feed, "feed", "db_path")), ("jobwatch.db",)),
        filters_path=str(_req(feed, "feed", "filters_path")),
        companies_path=str(_req(feed, "feed", "companies_path")),
        repo_path=str(_req(wf, "workflow", "repo_path")),
        # Only the one-time import reads the retired CSV now; optional.
        tracker_csv=str(wf["workflow"].get("tracker_csv") or ""),
        inbox_dir=str(_req(wf, "workflow", "inbox_dir")),
        repo_launch=str(wf["workflow"].get("repo_launch") or ""),
        tracker=TrackerConfig(status_values=list(applications.STATUSES)),
        jobs_page=JobsPageConfig(
            default_status=str(_req(jp, "default_status")),
            default_user_status=[str(v) for v in _req(jp, "default_user_status")],
            default_within_days=int(_req(jp, "default_within_days")),
            default_use_filters_yml=bool(_req(jp, "default_use_filters_yml")),
            user_status_values=[str(v) for v in _req(jp, "user_status_values")],
            **({"location_chips": [str(v) for v in jp["location_chips"]]}
               if isinstance(jp.get("location_chips"), list) else {}),
        ),
        runs=RunsConfig(
            runs_db=resolve_db(str(_req(app, "jobarr", "runs_db")), ("jobhub.db",)),
            runs_dir=str(_req(app, "jobarr", "runs_dir")),
            run_timeout_minutes=int(app_sec.get("run_timeout_minutes") or 15),
            model=str(app_sec.get("run_model", "sonnet") or ""),
            concurrency=int(app_sec.get("concurrency") or 2),
            resume_dir=str(app_sec.get("resume_dir") or ""),
            backup_remote=str(app_sec.get("resume_backup_remote") or ""),
        ),
        # Jobarr keeps its own backups/log next to config.yml (or the repo root
        # in dev). Overridable for Docker via env.
        backups_dir=str(env.get("BACKUPS") or (REPO_ROOT / "backups")),
        log_path=str(env.get("LOG") or (REPO_ROOT / "jobhub.log")),
        raw=data,
        adapters_dir=str(data.get("adapters_dir") or "/adapters"),
        adapters=_adapters_settings(data.get("adapters")),
    )
