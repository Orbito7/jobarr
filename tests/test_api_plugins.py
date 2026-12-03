"""POST /api/plugins/<key> and /api/plugins/<key>/remove (behind the login)."""

from __future__ import annotations

import pytest

from jobarr import plugins, runs
from tests.conftest import DEMO_JOB, ext_client, send_job


@pytest.fixture
def c(demo, monkeypatch, with_profile):
    return ext_client(demo, monkeypatch)


def _post(c, key, enabled):
    return c.post(f"/api/plugins/{key}", json={"enabled": enabled})


def test_switch_turns_a_plugin_off_and_on(c, demo):
    r = _post(c, "demo", False)
    assert r.status_code == 200 and r.get_json() == {"ok": True, "enabled": False}
    assert not plugins.enabled(demo, "demo")
    assert _post(c, "demo", True).get_json() == {"ok": True, "enabled": True}
    assert plugins.enabled(demo, "demo")


def test_switch_404_for_unknown_key(c):
    assert _post(c, "nosuch", False).status_code == 404


def test_switch_needs_a_boolean(c, demo):
    assert c.post("/api/plugins/demo", json={"enabled": "no"}).status_code == 400
    assert c.post("/api/plugins/demo", json={}).status_code == 400
    assert plugins.enabled(demo, "demo")


def test_switch_needs_the_login(cfg, monkeypatch, with_profile, demo):
    from jobarr.app import create_app
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    anon = create_app(demo).test_client()
    assert _post(anon, "demo", False).status_code == 401
    assert anon.post("/api/plugins/demo/remove").status_code == 401


def test_remove_refuses_with_queued_work(c, demo):
    assert send_job(c).status_code == 200  # one queued run, one autopilot row
    r = c.post("/api/plugins/demo/remove")
    assert r.status_code == 409
    assert r.get_json()["error"] == ("Demo still has 1 queued runs and 1 jobs waiting for "
                                     "autopilot. Let them finish or cancel them first.")
    assert plugins.enabled(demo, "demo")


def test_remove_turns_off_and_names_the_folder(c, demo):
    r = c.post("/api/plugins/demo/remove")
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "folder": "demo"}
    assert not plugins.enabled(demo, "demo")


def test_remove_ignores_finished_work(c, demo):
    from tests.conftest import finish_last_run
    from jobarr import autopilot
    send_job(c)
    finish_last_run(demo, "done")
    conn = runs.connect(demo.runs.runs_db)
    try:
        autopilot.set_cancelled(conn, "demo", DEMO_JOB["job_id"])
    finally:
        conn.close()
    assert c.post("/api/plugins/demo/remove").status_code == 200


def test_builtin_cannot_be_removed(cfg, builtins, monkeypatch):
    c = ext_client(cfg, monkeypatch)
    r = c.post("/api/plugins/greenhouse/remove")
    assert r.status_code == 400
    assert r.get_json()["error"] == "Built-in plug-ins can be turned off, not removed."
    assert plugins.enabled(cfg, "greenhouse")
    assert _post(c, "greenhouse", False).status_code == 200  # but it can be turned off
