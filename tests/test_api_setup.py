"""/api/setup."""

from __future__ import annotations

from jobarr import runs, settings, setup_state


def test_api_setup_shape(app):
    r = app.test_client().get("/api/setup")
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is True and body["complete"] is False
    assert [(s["key"], s["done"]) for s in body["steps"]] == [
        ("claude", True), ("resume", False), ("try", False)]
    base = {"key", "title", "done", "hint"}
    assert [set(s) for s in body["steps"]] == [base | {"command"}, base, base]


def test_api_setup_complete(app, cfg, with_profile):
    c = runs.connect(cfg.runs.runs_db)
    try:
        runs.create_run(c, kind="apply", inbox_relpath="jobs/inbox/a.txt", company="A", title="E")
    finally:
        c.close()
    body = app.test_client().get("/api/setup").get_json()
    assert body["complete"] is True and all(s["done"] for s in body["steps"])


def test_api_setup_needs_login(authed_app):
    assert authed_app.test_client().get("/api/setup").status_code == 401


def test_api_setup_shows_a_signed_out_worker(app, cfg):
    c = runs.connect(cfg.runs.runs_db)
    try:
        settings.set_value(c, setup_state.CLAUDE_LOGIN, "missing")
    finally:
        c.close()
    body = app.test_client().get("/api/setup").get_json()
    assert body["steps"][0]["done"] is False and body["complete"] is False
