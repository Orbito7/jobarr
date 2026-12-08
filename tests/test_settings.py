"""Settings table (Tailor at once) and /api/settings."""

from __future__ import annotations

import pytest

from jobarr import runs, settings


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


@pytest.fixture
def client(app):
    return app.test_client()


def test_default_until_set(conn):
    assert settings.get_concurrency(conn, 3) == 3


def test_default_is_clamped(conn):
    assert settings.get_concurrency(conn, 9) == 4
    assert settings.get_concurrency(conn, 0) == 1


def test_set_wins_over_default(conn):
    assert settings.set_concurrency(conn, 4) == 4
    assert settings.get_concurrency(conn, 2) == 4


@pytest.mark.parametrize("bad", [0, 5, True, "2", None, 2.5])
def test_rejects_out_of_range(conn, bad):
    with pytest.raises(ValueError):
        settings.set_concurrency(conn, bad)


def test_config_default(cfg):
    assert cfg.runs.concurrency == 2


def test_api_get_put(client):
    assert client.get("/api/settings").get_json() == {
        "ok": True, "tailor_at_once": 2, "footer_default": False, "feed_enabled": True,
        "autopilot_submit_when_ready": "visible", "autopilot_daily_limit": 25}
    r = client.put("/api/settings", json={"tailor_at_once": 3})
    assert r.status_code == 200 and r.get_json()["tailor_at_once"] == 3
    assert client.get("/api/settings").get_json()["tailor_at_once"] == 3
    r = client.put("/api/settings", json={"tailor_at_once": 9})
    assert r.status_code == 400 and r.get_json()["error"] == "Pick a number from 1 to 4."
