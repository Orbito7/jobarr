"""Ready to apply: finished jobs the user applies to by hand. Jobs autopilot is (or was)
applying to itself are left out, whatever their source; on the demo adapter."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobarr import runs
from jobarr.api import set_job_status
from jobarr.autopilot import set_applied, set_held_up
from tests.conftest import insert_job
from tests.test_api_runs import ACME, _make_run, _write_snapshot
from tests.test_autopilot import JID, SRC, _ready as _demo_ready


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


def _ready(c):
    return c.get("/api/runs").get_json()["ready_to_apply"]


def _pdfs(cfg, run):
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "R.pdf").write_bytes(b"%PDF")
    (out / "C.pdf").write_bytes(b"%PDF")


def _greenhouse_ready(cfg):
    insert_job(cfg)
    run = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, run)
    _pdfs(cfg, run)
    return run


def test_ready_to_apply_lists_jobs_autopilot_wont_apply(client_with_demo, cfg):
    run = _greenhouse_ready(cfg)
    ready = _ready(client_with_demo)
    assert [(r["run_id"], r["ats"], r["job_id"], r["autoapply"]) for r in ready] == [
        (run["id"], "greenhouse", "1", None)]
    assert ready[0]["title"] == "SWE Intern" and ready[0]["company_name"] == "Acme"
    assert ready[0]["source"] == "greenhouse" and ready[0]["ref"] is None


def test_ready_to_apply_leaves_out_autopilots_queue(client_with_demo, cfg, conn):
    _demo_ready(cfg, conn)  # Sent: pending, autopilot will apply it
    assert _ready(client_with_demo) == []
    set_applied(conn, SRC, JID)
    assert _ready(client_with_demo) == []


def test_handed_back_job_moves_to_ready_to_apply(client_with_demo, cfg, conn):
    _demo_ready(cfg, conn)
    set_held_up(conn, SRC, JID, "It may need applying on the employer's site", None)
    d = client_with_demo.get("/api/runs").get_json()
    assert [(r["source"], r["job_id"], r["autoapply"], r["last_error"])
            for r in d["ready_to_apply"]] == [
        (SRC, JID, "held_up", "It may need applying on the employer's site")]
    assert d["ready_to_apply"][0]["ref"] == f"REF-{JID}"
    assert d["ready_to_apply"][0]["company"] == "acme"
    # listed once: not also under Autopilot stopped
    assert d["autopilot_attention"] == []


def test_marked_applied_or_ignored_leaves_ready_to_apply(client_with_demo, cfg):
    _greenhouse_ready(cfg)
    set_job_status(cfg, "greenhouse", "acme", "1", "applied")
    assert _ready(client_with_demo) == []
    set_job_status(cfg, "greenhouse", "acme", "1", "ignored")
    assert _ready(client_with_demo) == []
    set_job_status(cfg, "greenhouse", "acme", "1", "interested")
    assert len(_ready(client_with_demo)) == 1


def test_ready_to_apply_needs_pdfs_and_a_job(client_with_demo, cfg):
    insert_job(cfg)
    _make_run(cfg, "done", job=ACME)  # no PDFs yet
    _make_run(cfg, "done")  # pasted, not linked to a job
    assert _ready(client_with_demo) == []


def test_ready_lists_everything_with_no_adapters(cfg, conn):
    """No adapter loaded and no queue rows: every finished job is the user's to apply to,
    a job stored under an adapter's key included."""
    run = _greenhouse_ready(cfg)
    demo_run = _demo_ready(cfg, conn)
    conn.execute("DELETE FROM autopilot")
    from jobarr.app import create_app
    ready = _ready(create_app(cfg).test_client())
    assert sorted((r["ats"], r["run_id"]) for r in ready) == sorted(
        [("greenhouse", run["id"]), (SRC, demo_run["id"])])
    assert all(r["autoapply"] is None and r["ref"] is None for r in ready)


def test_ready_item_says_whether_autopilot_can_take_it(client_with_demo, cfg):
    _greenhouse_ready(cfg)
    item = _ready(client_with_demo)[0]
    assert isinstance(item["autopilot_ready"], bool)
    # no apply plug-in for the board is loaded in this test app
    assert item["autopilot_ready"] is False


def test_runs_list_reports_the_autopilot_daily_limit(client_with_demo):
    lim = client_with_demo.get("/api/runs").get_json()["autopilot_limit"]
    assert set(lim) == {"applied_24h", "max", "reached"}
    assert lim["applied_24h"] == 0 and lim["reached"] is False
