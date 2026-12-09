"""/api/settings: Tailor at once plus the footer and feed switches."""

from __future__ import annotations

import pytest

from jobarr import db


@pytest.fixture
def client(app):
    return app.test_client()


def test_settings_round_trip_the_two_switches(client):
    d = client.get("/api/settings").get_json()
    assert d["footer_default"] is False and d["tailor_at_once"] == 2
    r = client.put("/api/settings", json={"footer_default": True})
    assert r.status_code == 200 and r.get_json()["footer_default"] is True
    assert r.get_json()["tailor_at_once"] == 2  # a subset leaves the rest alone
    r = client.put("/api/settings", json={"feed_enabled": False, "tailor_at_once": 3})
    d = r.get_json()
    assert d["feed_enabled"] is False and d["footer_default"] is True and d["tailor_at_once"] == 3
    d = client.get("/api/settings").get_json()
    assert d["feed_enabled"] is False and d["footer_default"] is True


def test_settings_reject_a_non_boolean_switch(client):
    r = client.put("/api/settings", json={"footer_default": "yes"})
    assert r.status_code == 400
    assert client.get("/api/settings").get_json()["footer_default"] is False


def test_feed_default_follows_the_jobs_table(client, cfg):
    assert client.get("/api/settings").get_json()["feed_enabled"] is True  # the app fixture has a job
    conn = db.write_conn(cfg.db_path)
    try:
        conn.execute("DELETE FROM jobs")
        conn.commit()
    finally:
        conn.close()
    assert client.get("/api/settings").get_json()["feed_enabled"] is False
    client.put("/api/settings", json={"feed_enabled": True})
    assert client.get("/api/settings").get_json()["feed_enabled"] is True


def test_autopilot_settings_default_round_trip_and_validation(client):
    d = client.get("/api/settings").get_json()
    assert d["autopilot_submit_when_ready"] == "visible" and d["autopilot_daily_limit"] == 25
    r = client.put("/api/settings", json={"autopilot_submit_when_ready": "hidden", "autopilot_daily_limit": 40})
    d = r.get_json()
    assert r.status_code == 200 and d["autopilot_submit_when_ready"] == "hidden"
    assert d["autopilot_daily_limit"] == 40 and d["tailor_at_once"] == 2
    d = client.get("/api/settings").get_json()
    assert d["autopilot_submit_when_ready"] == "hidden" and d["autopilot_daily_limit"] == 40
    for bad in ({"autopilot_submit_when_ready": "shown"}, {"autopilot_daily_limit": 0},
                {"autopilot_daily_limit": 201}, {"autopilot_daily_limit": "5"},
                {"autopilot_daily_limit": True}, {"autopilot_daily_limit": 1.5}):
        assert client.put("/api/settings", json=bad).status_code == 400
    d = client.get("/api/settings").get_json()
    assert d["autopilot_daily_limit"] == 40 and d["autopilot_submit_when_ready"] == "hidden"
