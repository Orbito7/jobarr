"""The web app's own autopilot routes: /api/autopilot/<source>/<job_id>/cancel and /requeue
(session login, not the extension key); on the demo adapter."""

from __future__ import annotations

import pytest

from jobarr import autopilot, runs
from jobarr.app import create_app
from tests.test_autopilot import JID, SRC, _job


@pytest.fixture
def client(demo, monkeypatch):
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    monkeypatch.setenv("JOBHUB_EXTENSION_KEY", "k")
    application = create_app(demo)
    application.config["TESTING"] = True
    return application.test_client()


def _row(cfg, source=SRC, job_id=JID):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return autopilot.get_row(conn, source, job_id)
    finally:
        conn.close()


def _queue(cfg, source=SRC, job_id=JID):
    _job(cfg, job_id=job_id, source=source)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.request_apply(conn, source, job_id)
    finally:
        conn.close()


def test_cancel_and_requeue_routes(client, cfg):
    _queue(cfg)
    cancel, requeue = f"/api/autopilot/{SRC}/{JID}/cancel", f"/api/autopilot/{SRC}/{JID}/requeue"
    # the extension key isn't enough: these need the login
    for url in (cancel, requeue):
        assert client.post(url, headers={"Authorization": "Bearer k"}).status_code == 401
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    r = client.post(cancel)
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "source": SRC, "job_id": JID, "posting_id": JID,
                            "status": "cancelled"}
    assert _row(cfg)["status"] == "cancelled"
    r = client.post(requeue)
    assert r.status_code == 200 and r.get_json()["requested_at"] == _row(cfg)["requested_at"]
    assert _row(cfg)["status"] == "pending"
    # an unknown job
    assert client.post(f"/api/autopilot/{SRC}/555/cancel").status_code == 404
    assert client.post(f"/api/autopilot/{SRC}/555/requeue").status_code == 404
    # the same id in another source is another job
    assert client.post(f"/api/autopilot/other/{JID}/cancel").status_code == 404


def test_requeue_an_applied_job_is_409(client, cfg):
    _queue(cfg)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.set_applied(conn, SRC, JID)
    finally:
        conn.close()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    r = client.post(f"/api/autopilot/{SRC}/{JID}/requeue")
    assert r.status_code == 409 and r.get_json() == {"ok": False, "error": "Already applied."}
    assert _row(cfg)["status"] == "applied"
