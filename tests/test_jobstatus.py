import subprocess
import sys


def test_jobstatus_imports_without_flask_or_jobwatch():
    code = ("import sys; sys.modules['jobarr.feed'] = None; sys.modules['requests'] = None; import jobarr.jobstatus; "
            "assert 'flask' not in sys.modules")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ------------------------------------------------- un-marking applied releases the row (any source)
import pytest  # noqa: E402

from jobarr import autopilot, ready, runs  # noqa: E402
from jobarr.jobstatus import set_job_status  # noqa: E402
from tests.test_autopilot import JID, SRC, _ready  # noqa: E402


@pytest.fixture
def conn(demo):
    from jobarr import plugins
    plugins.load(demo)
    c = runs.connect(demo.runs.runs_db)
    yield c
    c.close()


def _keys(cfg, conn):
    return [(r["ats"], r["job_id"]) for r in ready.ready_to_apply(cfg, conn)]


def test_unmarking_applied_releases_the_autopilot_row(cfg, conn):
    _ready(cfg, conn)
    autopilot.set_applied(conn, SRC, JID)
    set_job_status(cfg, SRC, "acme", JID, "applied", via="autopilot")
    set_job_status(cfg, SRC, "acme", JID, "")
    row = autopilot.get_row(conn, SRC, JID)
    assert row["status"] == "cancelled"
    assert row["last_error"] == autopilot.UNMARKED_REASON
    # the user's to apply to now: under Ready to apply, never queued by itself
    assert _keys(cfg, conn) == [(SRC, JID)]
    assert autopilot.queue_view(cfg, conn, SRC)["next"] is None
    assert autopilot.queue_state(cfg, conn, SRC, JID)["state"] == "stopped"
    # Apply now works again
    assert autopilot.requeue(conn, SRC, JID) is not None
    assert autopilot.get_row(conn, SRC, JID)["status"] == "pending"


def test_marking_applied_again_after_an_unmark_shows_applied(cfg, conn):
    _ready(cfg, conn)
    autopilot.set_applied(conn, SRC, JID)
    set_job_status(cfg, SRC, "acme", JID, "applied", via="autopilot")
    set_job_status(cfg, SRC, "acme", JID, "")
    set_job_status(cfg, SRC, "acme", JID, "applied")
    assert autopilot.queue_state(cfg, conn, SRC, JID)["state"] == "applied"
    assert _keys(cfg, conn) == []
    assert autopilot.queue_view(cfg, conn, SRC)["next"] is None


def test_unmarking_a_hand_marked_job_leaves_a_pending_row_alone(cfg, conn):
    _ready(cfg, conn)  # Sent: pending
    set_job_status(cfg, SRC, "acme", JID, "applied")  # by hand; the row stays pending
    set_job_status(cfg, SRC, "acme", JID, "")
    row = autopilot.get_row(conn, SRC, JID)
    assert row["status"] == "pending" and row["last_error"] is None
    assert autopilot.queue_view(cfg, conn, SRC)["next"]["job_id"] == JID


def test_unmarking_a_job_autopilot_never_had_adds_no_row(cfg, conn):
    from tests.conftest import insert_job
    insert_job(cfg)
    set_job_status(cfg, "greenhouse", "acme", "1", "applied")
    set_job_status(cfg, "greenhouse", "acme", "1", "")
    assert autopilot.get_row(conn, "greenhouse", "1") is None
    assert autopilot.rows(conn) == {}
