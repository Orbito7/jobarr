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


def test_claimed_submit_is_never_cleared_by_the_web_actions(client, cfg):
    from tests.test_autopilot import _ready
    conn = runs.connect(cfg.runs.runs_db)
    try:
        run = _ready(cfg, conn)  # inserts the job and its Send
        stamp = _row(cfg)["requested_at"]
        assert autopilot.claim(conn, cfg, SRC, JID, run["id"], stamp)[0] is True
    finally:
        conn.close()
    before = _row(cfg)
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    r = client.post(f"/api/autopilot/{SRC}/{JID}/requeue")
    assert r.status_code == 409 and r.get_json()["error"] == "Submit was already claimed for this job."
    r = client.post(f"/api/autopilot/{SRC}/{JID}/request")
    assert r.status_code == 409 and r.get_json()["error"] == "Submit was already claimed for this job."
    client.post(f"/api/autopilot/{SRC}/{JID}/cancel")
    assert _row(cfg) == before


def test_run_detail_and_jobs_report_the_submit_lock_step(client, cfg):
    from tests.test_autopilot import _ready
    conn = runs.connect(cfg.runs.runs_db)
    try:
        run = _ready(cfg, conn)
        assert client.post("/api/login", json={"password": "pw"}).status_code == 200
        assert client.get(f"/api/runs/{run['id']}").get_json()["run"]["autoapply_step"] is None
        stamp = _row(cfg)["requested_at"]
        assert autopilot.claim(conn, cfg, SRC, JID, run["id"], stamp)[0] is True
    finally:
        conn.close()
    detail = client.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert detail["autoapply"] == "held_up" and detail["autoapply_step"] == "submit-unconfirmed"
    got = client.get("/api/jobs?within=all&status=all&user_status=all").get_json()["rows"]
    job = next(j for j in got if (j["source"], j["job_id"]) == (SRC, JID))
    assert job["autoapply_step"] == "submit-unconfirmed"


# ---------------------------------------------------------------- POST .../request
from tests.conftest import companion_cfg, insert_job, switch_plugin  # noqa: E402


@pytest.fixture
def comp(cfg, builtins, monkeypatch):
    """A logged-in client on an app whose greenhouse and lever have an apply companion."""
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    c = companion_cfg(cfg)
    application = create_app(c)
    application.config["TESTING"] = True
    client = application.test_client()
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    return client


def _req(client, source="greenhouse", job_id="1"):
    return client.post(f"/api/autopilot/{source}/{job_id}/request")


def test_request_needs_the_login(cfg, builtins, monkeypatch):
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    monkeypatch.setenv("JOBHUB_EXTENSION_KEY", "k")
    application = create_app(companion_cfg(cfg))
    c = application.test_client()
    insert_job(cfg)
    r = c.post("/api/autopilot/greenhouse/1/request", headers={"Authorization": "Bearer k"})
    assert r.status_code == 401


def test_request_queues_a_built_in_job_with_a_companion(comp, cfg):
    insert_job(cfg)  # greenhouse, acme, job 1
    r = _req(comp)
    assert r.status_code == 200
    body = r.get_json()
    row = _row(cfg, "greenhouse", "1")
    assert row["status"] == "pending"
    assert body == {"ok": True, "source": "greenhouse", "job_id": "1", "posting_id": "1",
                    "requested_at": row["requested_at"]}
    # asking again is fine: pending again with a fresh stamp
    assert _req(comp).status_code == 200 and _row(cfg, "greenhouse", "1")["status"] == "pending"


def test_request_re_asks_for_a_failed_or_cancelled_job(comp, cfg):
    insert_job(cfg)
    assert _req(comp).status_code == 200
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.set_cancelled(conn, "greenhouse", "1")
    finally:
        conn.close()
    assert _row(cfg, "greenhouse", "1")["status"] == "cancelled"
    assert _req(comp).status_code == 200 and _row(cfg, "greenhouse", "1")["status"] == "pending"


def test_request_for_an_unknown_job_or_source_is_404(comp, cfg):
    insert_job(cfg)
    assert _req(comp, job_id="999").status_code == 404
    assert _req(comp, source="nosuch").status_code == 404
    # a built-in with no companion is no apply source
    insert_job(cfg, ats="ashby", job_id="5")
    r = _req(comp, source="ashby", job_id="5")
    assert r.status_code == 404 and r.get_json()["ok"] is False
    assert _row(cfg, "ashby", "5") is None
    assert _row(cfg, "greenhouse", "999") is None


def test_request_for_an_already_applied_job_is_409(comp, cfg):
    insert_job(cfg)
    insert_job(cfg, job_id="2")
    assert _req(comp, job_id="1").status_code == 200
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.set_applied(conn, "greenhouse", "1")
    finally:
        conn.close()
    r = _req(comp, job_id="1")
    assert r.status_code == 409 and r.get_json() == {"ok": False, "error": "Already applied."}
    assert _row(cfg, "greenhouse", "1")["status"] == "applied"
    # marked applied in the job list (no autopilot row)
    from jobarr import jobstatus
    jobstatus.set_job_status(cfg, "greenhouse", "acme", "2", "applied", via="test")
    assert _req(comp, job_id="2").status_code == 409
    assert _row(cfg, "greenhouse", "2") is None


def test_request_when_the_plugin_is_off_is_409(comp, cfg):
    insert_job(cfg)
    switch_plugin(cfg, "companion", False)
    r = _req(comp)
    assert r.status_code == 409 and "turned off" in r.get_json()["error"]
    switch_plugin(cfg, "companion", True)
    switch_plugin(cfg, "greenhouse", False)
    assert _req(comp).status_code == 409
    assert _row(cfg, "greenhouse", "1") is None


def test_request_on_the_demo_source_works_too(client, cfg):
    _job(cfg)
    assert client.post("/api/login", json={"password": "pw"}).status_code == 200
    r = client.post(f"/api/autopilot/{SRC}/{JID}/request")
    assert r.status_code == 200 and _row(cfg)["status"] == "pending"


def test_config_jobs_and_run_detail_show_a_companion_as_an_apply_source(comp, cfg):
    from tests.test_api_runs import _make_run
    insert_job(cfg)  # greenhouse acme 1
    insert_job(cfg, ats="ashby", job_id="5")
    conf = comp.get("/api/config").get_json()
    by_key = {s["key"]: s for s in conf["sources"]}
    assert by_key["greenhouse"]["autopilot"] is True and by_key["lever"]["autopilot"] is True
    assert "ashby" not in by_key and conf["autopilot"] is True
    abilities = {p["key"]: p["abilities"] for p in conf["plugins"]}
    assert "apply" in abilities["greenhouse"] and "apply" not in abilities["ashby"]

    def jobs():
        got = comp.get("/api/jobs?within=all&status=all&user_status=all").get_json()["rows"]
        return {(j["source"], j["job_id"]): j for j in got}

    assert jobs()[("greenhouse", "1")]["autoapply"] is None
    assert jobs()[("ashby", "5")]["autoapply"] is None and jobs()[("ashby", "5")]["posting_id"] is None
    assert jobs()[("greenhouse", "1")]["posting_id"] == "1"
    assert _req(comp).status_code == 200
    assert jobs()[("greenhouse", "1")]["autoapply"] == "pending"
    # the run page learns the job's source, mark and autopilot status
    run = _make_run(cfg, "done", job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    detail = comp.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert detail["source"] == "greenhouse" and detail["autoapply"] == "pending"
    assert detail["user_status"] == ""


def test_request_without_a_password_is_503(cfg, builtins, monkeypatch):
    monkeypatch.delenv("JOBHUB_PASSWORD", raising=False)
    monkeypatch.delenv("JOBARR_PASSWORD", raising=False)
    application = create_app(companion_cfg(cfg))
    application.config["TESTING"] = True
    insert_job(cfg)
    r = application.test_client().post("/api/autopilot/greenhouse/1/request")
    assert r.status_code == 503 and r.get_json()["error"] == "runs disabled: set JOBARR_PASSWORD"
    assert _row(cfg, "greenhouse", "1") is None


def test_boards_filter_keeps_a_built_in_board_that_has_a_companion(comp, cfg):
    insert_job(cfg)  # greenhouse
    insert_job(cfg, ats="ashby", job_id="5")
    r = comp.get("/api/jobs?src=boards&status=all&use_filters=0&within=all")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert {j["source"] for j in r.get_json()["rows"]} == {"greenhouse", "ashby"}


def test_apply_url_hook_shows_on_jobs_and_run_detail(cfg, builtins, monkeypatch):
    from tests.conftest import companion_cfg, COMPANION_BODY, insert_job
    from tests.test_api_runs import _make_run
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    body = COMPANION_BODY.replace("    def ingest", "    def apply_url(self, job):\n"
                                  "        return 'https://job-boards.greenhouse.io/acme/jobs/' + job['job_id']\n"
                                  "    def ingest")
    application = create_app(companion_cfg(cfg, body))
    application.config["TESTING"] = True
    c = application.test_client()
    assert c.post("/api/login", json={"password": "pw"}).status_code == 200
    insert_job(cfg)  # greenhouse acme 1, url http://x/1
    insert_job(cfg, ats="ashby", job_id="5")  # no hook for ashby
    rows = {j["source"]: j for j in
            c.get("/api/jobs?within=all&status=all&user_status=all").get_json()["rows"]}
    assert rows["greenhouse"]["apply_url"] == "https://job-boards.greenhouse.io/acme/jobs/1"
    assert rows["greenhouse"]["url"] == "http://x/1"
    assert rows["ashby"]["apply_url"] is None
    run = _make_run(cfg, "done", job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    assert c.get(f"/api/runs/{run['id']}").get_json()["run"]["apply_url"] == \
        "https://job-boards.greenhouse.io/acme/jobs/1"


def test_apply_url_is_none_without_a_hook_or_when_it_fails(comp, cfg):
    from tests.conftest import insert_job
    from tests.test_api_runs import _make_run
    insert_job(cfg)
    run = _make_run(cfg, "done", job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    assert comp.get(f"/api/runs/{run['id']}").get_json()["run"]["apply_url"] is None
