"""Shared fixtures: a Config wired to temp paths, and a temp jobwatch DB."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobarr import applications
from jobarr.config import (
    Config,
    JobsPageConfig,
    RunsConfig,
    TrackerConfig,
)
from jobarr.feed import db as jw_db

# jobwatch's fixtures, reused for JD-extraction tests. They live in tests/feed/fixtures in this repo.
JOBWATCH_FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "feed" / "fixtures"


_ORIG_SQLITE_CONNECT = None


def pytest_sessionstart(session):
    """Use PRAGMA synchronous = OFF on temp SQLite DBs during pytest."""
    global _ORIG_SQLITE_CONNECT
    import sqlite3
    if _ORIG_SQLITE_CONNECT is not None:
        return
    _ORIG_SQLITE_CONNECT = sqlite3.connect

    def _fast_connect(*args, **kwargs):
        conn = _ORIG_SQLITE_CONNECT(*args, **kwargs)
        first = str(args[0]) if args else ""
        if not (first.startswith("file:") and "mode=ro" in first):
            try:
                conn.execute("PRAGMA synchronous = OFF")
            except sqlite3.Error:
                pass
        return conn

    sqlite3.connect = _fast_connect


def pytest_sessionfinish(session, exitstatus):
    global _ORIG_SQLITE_CONNECT
    if _ORIG_SQLITE_CONNECT is not None:
        import sqlite3
        sqlite3.connect = _ORIG_SQLITE_CONNECT
        _ORIG_SQLITE_CONNECT = None


def pytest_configure(config):
    config.addinivalue_line("markers", "no_profile: the test needs no saved Profile and must not create jobhub.db")


@pytest.fixture
def cfg(tmp_path) -> Config:
    repo = tmp_path / "jobHunt"
    inbox = repo / "jobs" / "inbox"
    inbox.mkdir(parents=True)
    tracker_csv = repo / "applications.csv"
    db_path = tmp_path / "jobwatch.db"
    # Materialize an empty jobwatch DB (creates the jobs table + WAL).
    jw_db.connect(str(db_path)).close()

    return Config(
        db_path=str(db_path),
        filters_path=str(tmp_path / "filters.yml"),   # absent -> no filters
        companies_path=str(tmp_path / "companies.yml"),
        repo_path=str(repo),
        tracker_csv=str(tracker_csv),
        inbox_dir=str(inbox),
        repo_launch="cd jobHunt && claude",
        tracker=TrackerConfig(status_values=list(applications.STATUSES)),
        jobs_page=JobsPageConfig(
            default_status="active",
            default_user_status=["untouched", "interested"],
            default_within_days=30,
            default_use_filters_yml=False,
            user_status_values=["", "interested", "applied", "ignored"],
        ),
        runs=RunsConfig(
            runs_db=str(tmp_path / "jobhub.db"),
            runs_dir=str(tmp_path / "runs"),
        ),
        backups_dir=str(tmp_path / "backups"),
        log_path=str(tmp_path / "jobhub.log"),
        # no adapters unless a test asks (the `demo` fixture, with_adapter): never the
        # machine's own /adapters
        adapters_dir=str(tmp_path / "no-adapters"),
    )


def _real_builtin():
    from jobarr import plugins
    return plugins.BUILTIN


REAL_BUILTIN = _real_builtin()


@pytest.fixture(autouse=True)
def _fresh_adapter_registry(monkeypatch):
    """The adapter registry is process-wide: every test starts and ends with it empty. The
    built-in plug-ins are off unless a test asks for them (the `builtins` fixture), so a
    test of add-on loading sees only its own add-ons."""
    from jobarr import plugins
    monkeypatch.setattr(plugins, "BUILTIN", ())
    plugins.reset()
    yield
    plugins.reset()


@pytest.fixture
def builtins(monkeypatch):
    """The five built-in plug-ins loaded (no add-ons), as the poller loads them with no app YAML."""
    from types import SimpleNamespace
    from jobarr import plugins
    monkeypatch.setattr(plugins, "BUILTIN", REAL_BUILTIN)
    reg = plugins.load(SimpleNamespace(adapters_dir="", adapters={}, raw={}))
    assert reg.keys() == list(plugins.BUILTIN), reg.errors
    return reg


@pytest.fixture
def demo(cfg) -> Config:
    """`cfg` pointed at the demo adapter (examples/adapter-demo). Call plugins.load(demo)."""
    import dataclasses
    return dataclasses.replace(
        cfg, adapters_dir=str(Path(__file__).resolve().parents[1] / "examples" / "adapter-demo"))


@pytest.fixture(autouse=True)
def _no_answer_tasks(monkeypatch):
    """The answers-only step is off unless a test asks for it (tests/test_answer_tasks.py puts
    the real `ensure` back): a ready job with no saved answers would otherwise wait for it."""
    from jobarr import answer_tasks
    monkeypatch.setattr(answer_tasks, "ensure", lambda *a, **k: False)


@pytest.fixture(autouse=True)
def _no_real_password(monkeypatch):
    """Keep a JOBARR_PASSWORD or JOBHUB_PASSWORD from the real environment out of every test."""
    monkeypatch.delenv("JOBARR_PASSWORD", raising=False)
    monkeypatch.delenv("JOBHUB_PASSWORD", raising=False)


def insert_job(cfg, *, ats="greenhouse", company="acme", company_name="Acme",
               job_id="1", title="SWE Intern", url="http://x/1", raw=None) -> None:
    """Insert one active jobwatch row (default: the greenhouse Acme job)."""
    from jobarr import db

    if raw is None:
        raw = json.dumps({"content": "<p>Hello world JD</p>"})
    db.migrate(cfg.db_path)
    conn = db.write_conn(cfg.db_path)
    conn.execute(
        "INSERT INTO jobs (ats, company, company_name, job_id, title, location, "
        "url, raw, first_seen, last_seen, status) VALUES "
        "(?,?,?,?,?,'Metropolis',?,?,"
        "'2026-07-06T00:00:00+00:00','2026-07-06T00:00:00+00:00','active')",
        (ats, company, company_name, job_id, title, url, raw),
    )
    conn.commit()
    conn.close()


def _make_app(cfg):
    from jobarr.app import create_app

    insert_job(cfg)
    application = create_app(cfg)
    application.config["TESTING"] = True
    return application


@pytest.fixture
def app(cfg):
    """The app with no JOBHUB_PASSWORD (localhost dev mode) + the Acme job."""
    return _make_app(cfg)


@pytest.fixture
def authed_app(cfg, monkeypatch):
    """The app with JOBHUB_PASSWORD=pw set before create_app + the Acme job."""
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    return _make_app(cfg)


@pytest.fixture
def logged_in(authed_app):
    """A test client already logged in to `authed_app`."""
    client = authed_app.test_client()
    r = client.post("/api/login", json={"password": "pw"})
    assert r.status_code == 200
    return client


MASTER_TEX = (Path(__file__).parent / "fixtures" / "master.tex").read_text(encoding="utf-8")
JORDAN = {"full_name": "Jordan Avery", "short_name": "Jordan", "email": "jordan.avery@example.com",
          "phone": "555-010-0199", "signoff": "Example University Computer Science",
          "links": ["https://example.com", "https://linkedin.com/in/jordan-avery",
                    "https://github.com/jordan-avery"]}


@pytest.fixture
def with_profile(cfg):
    """The made-up Profile and a live resume (not the template) saved in jobhub.db: first-run
    setup is done, so runs can be queued and claimed."""
    from jobarr import profile, resume_store, runs, settings
    c = runs.connect(cfg.runs.runs_db)
    try:
        profile.save(c, JORDAN)
        if resume_store.is_template(resume_store.live(c)):
            resume_store.add_version(c, MASTER_TEX, source="import", note="",
                                     expected_live=resume_store.live_id(c))
    finally:
        c.close()
    return JORDAN


@pytest.fixture
def client_with_demo(demo):
    """The app with the demo adapter loaded (no password, no Profile)."""
    from jobarr.app import create_app
    application = create_app(demo)
    application.config["TESTING"] = True
    return application.test_client()


def switch_plugin(cfg, key: str, enabled: bool) -> None:
    """Turn a plug-in on or off in the job store, as the Settings switch does."""
    from jobarr import db
    conn = db.write_conn(cfg.db_path)
    try:
        jw_db.set_plugin_enabled(conn, key, enabled)
    finally:
        conn.close()


def with_adapter(cfg, key: str, body: str = "", label: str = "") -> Config:
    """`cfg` with a made-up adapter `key` in its own adapters folder, loaded. `body` is extra
    class lines (e.g. "requires_footer = True" or a method), indented by this helper."""
    import dataclasses
    import textwrap
    from jobarr import plugins
    root = Path(cfg.repo_path).parent / "adapters"
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "__init__.py").write_text(
        "class A:\n"
        "    api = 2\n"
        f"    key = {key!r}\n"
        f"    label = {(label or key.title())!r}\n"
        "    autopilot = True\n"
        "    def ingest(self, payload):\n"
        "        return payload\n"
        + textwrap.indent(textwrap.dedent(body), "    ") + "\n"
        "PLUGIN = A()\n", encoding="utf-8")
    out = dataclasses.replace(cfg, adapters_dir=str(root))
    reg = plugins.load(out)
    assert key in reg.keys(), reg.errors
    return out


# ---------------------------------------------------------------- the extension API on the demo
EXT_HEADERS = {"Authorization": "Bearer k"}
DEMO_JOB = {"job_id": "100", "company": "acme", "organization": "Acme Corp", "title": "Data Intern",
            "url": "https://example.com/jobs/100", "description": "Build data pipelines in Python.",
            "location": "Metropolis", "ref": "REF-100", "deadline": "2026-12-01"}


def ext_client(cfg, monkeypatch):
    """A test client for `cfg`'s app with the extension key "k" set."""
    from jobarr.app import create_app
    monkeypatch.setenv("JOBHUB_EXTENSION_KEY", "k")
    application = create_app(cfg)
    application.config["TESTING"] = True
    return application.test_client()


@pytest.fixture
def ext(demo, monkeypatch, with_profile):
    """The extension's client on the demo adapter, with a Profile saved."""
    return ext_client(demo, monkeypatch)


def send_job(c, source="demo", **over):
    """The extension sends DEMO_JOB (with `over`) to /api/ext/<source>/postings."""
    return c.post(f"/api/ext/{source}/postings", headers=EXT_HEADERS, json={**DEMO_JOB, **over})


def run_rows(cfg) -> list[dict]:
    from jobarr import runs
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY id")]
    finally:
        conn.close()


def finish_last_run(cfg, status, fit=None) -> None:
    from jobarr import runs
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = run_rows(cfg)[-1]["id"]
        runs.claim_next(conn)
        runs.finish_run(conn, rid, status, fit=fit)
    finally:
        conn.close()


def ready_demo_run(cfg, c, **snap) -> dict:
    """Send the demo job and finish its run with a valid result and both PDFs."""
    from tests.test_api_runs import _write_snapshot
    send_job(c)
    finish_last_run(cfg, "done")
    run = run_rows(cfg)[-1]
    _write_snapshot(cfg, run, **snap)
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "R.pdf").write_bytes(b"%PDF-resume")
    (out / "C.pdf").write_bytes(b"%PDF-cover")
    return run


# ---------------------------------------------------------------- a companion on built-in boards
COMPANION_BODY = '''
class A:
    api = 2
    key = "companion"
    label = "Companion"
    extends = ("greenhouse", "lever")
    autopilot = True
    def ingest(self, payload, source=None):
        if not isinstance(payload, dict):
            raise PluginError("bad")
        return {**payload, "extra": {"seen_source": source}}
PLUGIN = A()
'''


def companion_cfg(cfg, body: str = COMPANION_BODY) -> Config:
    """`cfg` with a companion add-on (`companion`, extends greenhouse and lever) in its own
    adapters folder. Use with the `builtins` fixture; the caller loads or creates the app."""
    import dataclasses
    root = Path(cfg.repo_path).parent / "adapters"
    folder = root / "companion"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "__init__.py").write_text(
        "from jobarr.plugin_api import PluginError\n" + body, encoding="utf-8")
    return dataclasses.replace(cfg, adapters_dir=str(root))
