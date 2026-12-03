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
