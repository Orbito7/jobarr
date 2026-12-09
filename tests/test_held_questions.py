"""Questions the live form still needs: the extension's held-up report, run detail, the run
page's save path and requeue."""
from __future__ import annotations

import pytest

from jobarr import autopilot, freetext, memory, runs
from tests.conftest import EXT_HEADERS as H, ext_client, ready_demo_run
from tests.test_api_extension import JID, _result, _row, _sql
from tests.test_freetext import _client as web_client

QS = [{"question": "Please include a shareable YouTube link", "type": "text"},
      {"question": "Availability for Summer 2027?", "type": "select", "options": ["Yes", "No"]},
      {"question": "Upload a portfolio", "type": "file"}]


def _held(demo, ext, questions=QS):
    run = ready_demo_run(demo, ext)
    r = _result(ext, JID, "held_up", error="needs answers", step="form", questions=questions)
    assert r.status_code == 200
    return run


def test_report_stores_replaces_and_clears(ext, demo):
    ready_demo_run(demo, ext)
    assert _row(demo)["held_questions"] is None
    _result(ext, JID, "held_up", error="x", step="form", questions=QS)
    assert autopilot.held_questions(_row(demo)) == QS
    _sql(demo, "UPDATE autopilot SET status='pending'")
    _result(ext, JID, "held_up", error="x", step="form", questions=QS[:1])
    assert autopilot.held_questions(_row(demo)) == QS[:1]
    _sql(demo, "UPDATE autopilot SET status='pending'")
    _result(ext, JID, "held_up", error="x")  # none listed: cleared
    assert autopilot.held_questions(_row(demo)) == []
    _sql(demo, "UPDATE autopilot SET status='pending'")
    _result(ext, JID, "held_up", error="x", questions=QS)
    _sql(demo, "UPDATE autopilot SET status='pending'")
    assert _result(ext, JID, "applied").status_code == 200
    assert _row(demo)["held_questions"] is None


@pytest.mark.parametrize("bad", [
    "x", [{"question": "q", "type": "weird"}], [{"question": "", "type": "text"}],
    [{"question": "q" * 501, "type": "text"}], [{"question": "q", "type": "select", "options": "a"}],
    [{"question": "q", "type": "select", "options": ["a"] * 51}],
    [{"question": "q", "type": "select", "options": ["a" * 201]}],
    [{"question": "q", "type": "text"}] * 31, ["q"]])
def test_report_validation(ext, demo, bad):
    ready_demo_run(demo, ext)
    assert _result(ext, JID, "held_up", error="x", questions=bad).status_code == 400
    assert _row(demo)["status"] == "pending"


def test_run_detail_held_questions_filtered(demo, monkeypatch, with_profile):
    ext = ext_client(demo, monkeypatch)
    run = _held(demo, ext)
    c = web_client(demo, monkeypatch)
    url = f"/api/runs/{run['id']}"
    assert c.get(url).get_json()["run"]["held_questions"] == QS
    freetext.save(demo.runs.runs_dir, run["id"], [
        {"question": "please include a shareable youtube link", "answer": "https://y.t/x",
         "needs_user": False, "edited": True},
        {"question": "Availability for Summer 2027?", "answer": "", "needs_user": True}])
    got = c.get(url).get_json()["run"]["held_questions"]
    assert [q["question"] for q in got] == [QS[1]["question"], QS[2]["question"]]
    _sql(demo, "UPDATE autopilot SET status='pending'")
    assert c.get(url).get_json()["run"]["held_questions"] == []


def test_put_adds_new_question_and_remembers(demo, monkeypatch, with_profile):
    ext = ext_client(demo, monkeypatch)
    run = _held(demo, ext)
    c = web_client(demo, monkeypatch)
    url = f"/api/runs/{run['id']}/application-answers"
    r = c.put(url, json={"answers": [{"question": QS[0]["question"], "answer": " https://y.t/x "},
                                     {"question": "Empty one", "answer": ""}]})
    assert r.status_code == 200
    assert r.get_json()["answers"] == [{"question": QS[0]["question"], "answer": "https://y.t/x",
                                        "needs_user": False, "edited": True}]
    conn = runs.connect(demo.runs.runs_db)
    try:
        facts = [f["fact"] for f in memory.list_facts(conn)]
    finally:
        conn.close()
    assert any("shareable YouTube link" in f for f in facts)
    # no answers file and an empty answer is still the old 404
    assert c.put(f"/api/runs/999/application-answers", json={"answers": []}).status_code == 404
    c.put(url, json={"answers": [{"question": "Availability for Summer 2027?", "answer": "Yes"}]})
    assert c.get(f"/api/runs/{run['id']}").get_json()["run"]["held_questions"] == [QS[2]]


def test_web_requeue_clears_hold(demo, monkeypatch, with_profile):
    ext = ext_client(demo, monkeypatch)
    _held(demo, ext)
    c = web_client(demo, monkeypatch)
    assert c.post(f"/api/autopilot/demo/{JID}/requeue").status_code == 200
    assert _row(demo)["status"] == "pending"


def test_run_detail_reports_autopilot_state(demo, monkeypatch, with_profile):
    ext = ext_client(demo, monkeypatch)
    run = _held(demo, ext)
    c = web_client(demo, monkeypatch)
    got = c.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert got["autoapply_state"] == "held_up"
    assert got["autoapply_label"].startswith("Held up")
    assert got["applied_at"] is None
    _sql(demo, "UPDATE autopilot SET status='applied'")
    got = c.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert got["autoapply_state"] == "applied"
    assert got["applied_at"]
