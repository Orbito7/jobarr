"""Password login gating /api."""

from __future__ import annotations

import pytest

from jobarr import auth, db
from jobarr.app import create_app


@pytest.fixture
def locked(cfg, monkeypatch):
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    db.migrate(cfg.db_path)
    app = create_app(cfg)
    app.config["TESTING"] = True
    return app


def test_api_requires_login(locked):
    r = locked.test_client().get("/api/jobs")
    assert r.status_code == 401
    assert r.get_json()["error"] == "login required"


def test_login_wrong_password(locked):
    r = locked.test_client().post("/api/login", json={"password": "nope"})
    assert r.status_code == 401
    assert r.get_json() == {"ok": False, "error": "Wrong password."}


def test_login_then_access(locked):
    c = locked.test_client()
    assert c.post("/api/login", json={"password": "pw"}).get_json() == {"ok": True}
    assert c.get("/api/config").status_code == 200
    assert c.post("/api/logout").status_code == 200
    assert c.get("/api/config").status_code == 401


def test_session_endpoint_open(locked):
    r = locked.test_client().get("/api/session")
    assert r.status_code == 200
    assert r.get_json()["auth_required"] is True
    assert r.get_json()["authenticated"] is False


def test_spa_shell_public(locked):
    assert locked.test_client().get("/").status_code == 200


def test_no_password_open(cfg):
    db.migrate(cfg.db_path)
    app = create_app(cfg)
    c = app.test_client()
    assert c.get("/api/jobs").status_code == 200
    assert c.get("/api/session").get_json()["auth_required"] is False
    with app.app_context():
        assert auth.runs_enabled() is False


def test_runs_enabled_uses_flag_captured_at_init(locked, monkeypatch):
    # The gate and runs_enabled() must agree: both use the password seen at
    # create_app, not whatever the env says later.
    monkeypatch.delenv("JOBHUB_PASSWORD")
    with locked.app_context():
        assert auth.runs_enabled() is True


def test_runs_enabled_ignores_env_set_after_init(cfg, monkeypatch):
    db.migrate(cfg.db_path)
    app = create_app(cfg)
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    with app.app_context():
        assert auth.runs_enabled() is False


@pytest.mark.parametrize("body", [["x"], "pw", 1, None])
def test_login_non_object_json_is_401_not_500(locked, body):
    r = locked.test_client().post("/api/login", json=body)
    assert r.status_code == 401
    assert r.get_json()["ok"] is False


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api"),
        ("GET", "/api/session/"),
        ("GET", "/api/whatever"),
        ("HEAD", "/api/jobs"),
        ("OPTIONS", "/api/runs"),
        ("POST", "/api/runs"),
        ("GET", "/api/resume"),
        ("POST", "/api/resume/drafts"),
        ("POST", "/api/resume/unlock"),
        ("GET", "/api/resume/files/versions/1/resume.pdf"),
    ],
)
def test_gate_covers_every_api_path(locked, method, path):
    r = locked.test_client().open(path, method=method)
    assert r.status_code == 401
