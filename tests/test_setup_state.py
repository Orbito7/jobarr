"""First-run setup: the three steps, and what refuses a run until they are done."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobarr import profile, resume_store, runs, settings, setup_state
from jobarr.setup_state import blocking, claude_login_state, steps
from tests.conftest import JORDAN, MASTER_TEX


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


def _keys(conn, cfg):
    return [(s["key"], s["done"]) for s in steps(cfg, conn)]


def test_login_ok_with_a_token(tmp_path):
    assert claude_login_state(tmp_path, {"CLAUDE_CODE_OAUTH_TOKEN": "x"}) == "ok"


def test_login_ok_with_credentials(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".credentials.json").write_text('{"a": 1}')
    assert claude_login_state(tmp_path, {}) == "ok"


def test_login_missing(tmp_path):
    assert claude_login_state(tmp_path, {}) == "missing"
    assert claude_login_state(tmp_path, {"CLAUDE_CODE_OAUTH_TOKEN": "  "}) == "missing"


def test_empty_credentials_file_is_missing(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".credentials.json").write_text("")
    assert claude_login_state(tmp_path, {}) == "missing"


def test_fresh_install_steps(conn, cfg):
    assert _keys(conn, cfg) == [("claude", True), ("resume", False), ("try", False)]
    by = {s["key"]: s for s in steps(cfg, conn)}
    assert by["claude"]["title"] == "Sign in to Claude" and by["claude"]["hint"] == ""
    assert by["claude"]["command"].startswith("docker compose -f deploy/compose.yaml")
    assert "command" not in by["resume"] and "command" not in by["try"]
    assert by["resume"]["title"] == "Add your resume and details"
    assert by["resume"]["hint"] == ("Upload your resume as a PDF or paste its text. "
                                    "You'll check it before it's saved.")
    assert by["try"]["title"] == "Try it on a job"
    assert by["try"]["hint"] == "Paste a job description to get a tailored resume and cover letter."


def test_claude_step_open_when_the_worker_says_missing(conn, cfg):
    settings.set_value(conn, setup_state.CLAUDE_LOGIN, "missing")
    s = steps(cfg, conn)[0]
    assert s["done"] is False
    assert s["hint"] == "Run this once, sign in with /login, then /exit:"
    assert s["command"] == ("docker compose -f deploy/compose.yaml --env-file .env "
                            "exec claude-code claude")
    settings.set_value(conn, setup_state.CLAUDE_LOGIN, "ok")
    assert steps(cfg, conn)[0]["done"] is True


def test_existing_install_is_complete_except_nothing(conn, cfg):
    """The user's install: a live resume that is not the template, a complete Profile, runs."""
    profile.save(conn, JORDAN)
    resume_store.add_version(conn, MASTER_TEX, source="import", note="",
                             expected_live=resume_store.live_id(conn))
    runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                    company="Acme", title="Eng")
    assert all(s["done"] for s in steps(cfg, conn))
    assert blocking(cfg, conn) is None


def test_resume_step_needs_both_the_resume_and_the_profile(conn, cfg):
    resume_store.add_version(conn, MASTER_TEX, source="import", note="", expected_live=None)
    assert _keys(conn, cfg)[1] == ("resume", False)
    profile.save(conn, JORDAN)
    assert _keys(conn, cfg)[1] == ("resume", True)


def test_blocking_messages(conn, cfg):
    assert blocking(cfg, conn) == "Add your resume and details first (see Home)."
    settings.set_value(conn, setup_state.CLAUDE_LOGIN, "missing")
    assert blocking(cfg, conn) == "Sign in to Claude first (see Home)."
    profile.save(conn, JORDAN)
    resume_store.add_version(conn, MASTER_TEX, source="import", note="", expected_live=None)
    assert blocking(cfg, conn) == "Sign in to Claude first (see Home)."
    settings.set_value(conn, setup_state.CLAUDE_LOGIN, "ok")
    assert blocking(cfg, conn) is None


def test_undo_back_to_the_template_reopens_the_resume_step(logged_in, cfg, conn):
    profile.save(conn, JORDAN)
    t = resume_store.seed_template(conn, MASTER_TEX)
    v = resume_store.add_version(conn, MASTER_TEX + "\n% edited", source="import", note="",
                                 expected_live=t)
    client = logged_in
    assert client.get("/api/setup").get_json()["steps"][1]["done"] is True
    assert client.post("/api/resume/undo", json={"expected_live_id": v}).status_code == 200
    assert resume_store.live_id(conn) != v
    assert client.get("/api/setup").get_json()["steps"][1]["done"] is False
    r = client.post("/api/runs", json={"intake": {
        "company": "Beta", "title": "Dev", "description": "JD"}})
    assert r.status_code == 409
    assert r.get_json()["error"] == "Add your resume and details first (see Home)."
    assert r.get_json()["code"] == "profile_incomplete"


def test_setup_endpoint_carries_the_blocking_message(logged_in, cfg, conn):
    body = logged_in.get("/api/setup").get_json()
    assert body["blocking"] == "Add your resume and details first (see Home)."
    settings.set_value(conn, setup_state.CLAUDE_LOGIN, "missing")
    assert logged_in.get("/api/setup").get_json()["blocking"] == "Sign in to Claude first (see Home)."
