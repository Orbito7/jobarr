"""`/api/applications*`: the Tracker's list, edits, undo, search and CSV export."""

from __future__ import annotations

import csv
import io

import pytest

from jobarr import applications as apps
from jobarr import runs


@pytest.fixture
def client(app):
    return app.test_client()


def _add(cfg, company="Acme", role="SWE Intern", key=None, status="applied"):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        i = apps.record_applied(conn, posting_key=key, company=company, role=role,
                                source="greenhouse", posting_url=None, via="mark_applied")
        if status != "applied":
            apps.set_status(conn, i, status, "tracker")
        return i
    finally:
        conn.close()


def test_list_filters_by_status(client, cfg):
    a = _add(cfg, key="k/1")
    b = _add(cfg, company="Initech", key="k/2", status="OA")
    body = client.get("/api/applications").get_json()
    assert {r["id"] for r in body["applications"]} == {a, b}
    assert body["status_values"] == ["", "prepared", "applied", "OA", "interview", "offer",
                                     "rejected", "ghosted", "withdrew", "declined", "closed"]
    only = client.get("/api/applications?status=OA").get_json()["applications"]
    assert [r["id"] for r in only] == [b]


def test_patch_status_returns_event_and_undo_works(client, cfg):
    a = _add(cfg)
    r = client.patch(f"/api/applications/{a}", json={"status": "rejected"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["application"]["status"] == "rejected" and body["event_id"]
    u = client.post(f"/api/applications/events/{body['event_id']}/undo")
    assert u.status_code == 200 and u.get_json()["application"]["status"] == "applied"


def test_patch_notes(client, cfg):
    a = _add(cfg)
    r = client.patch(f"/api/applications/{a}", json={"notes": "called back"})
    assert r.status_code == 200
    assert r.get_json()["application"]["notes"] == "called back"
    assert r.get_json()["event_id"] is None


def test_patch_bad_status_400(client, cfg):
    a = _add(cfg)
    r = client.patch(f"/api/applications/{a}", json={"status": "maybe"})
    assert r.status_code == 400 and r.get_json()["error"] == "Unknown status: maybe"


def test_patch_missing_row_404(client):
    r = client.patch("/api/applications/999", json={"status": "OA"})
    assert r.status_code == 404


def test_undo_conflict_409(client, cfg):
    a = _add(cfg)
    first = client.patch(f"/api/applications/{a}", json={"status": "OA"}).get_json()["event_id"]
    client.patch(f"/api/applications/{a}", json={"status": "interview"})
    r = client.post(f"/api/applications/events/{first}/undo")
    assert r.status_code == 409
    assert r.get_json()["error"] == "That row changed since; undo from the Tracker."


def test_search_matches_company_and_role(client, cfg):
    a = _add(cfg, company="Sunbeam Labs", role="Data Analyst", key="k/1")
    b = _add(cfg, company="Acme", role="Sunrise Platform", key="k/2")
    _add(cfg, company="Initech", role="QA", key="k/3")
    got = client.get("/api/applications/search?q=sun").get_json()["applications"]
    assert {r["id"] for r in got} == {a, b}


def test_search_skips_unsent_rows(client, cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        apps.record_prepared(conn, posting_key="k/9", company="Sunbeam Labs", role="X",
                             source="", posting_url=None, fit_notes="", run_id=None)
    finally:
        conn.close()
    assert client.get("/api/applications/search?q=sun").get_json()["applications"] == []


def test_search_escapes_like_wildcards(client, cfg):
    a = _add(cfg, company="50% Co", key="k/1")
    _add(cfg, company="500 Co", key="k/2")
    _add(cfg, company="A_B", key="k/3")
    got = client.get("/api/applications/search?q=50%25").get_json()["applications"]
    assert [r["id"] for r in got] == [a]
    assert client.get("/api/applications/search?q=_").get_json()["applications"][0]["company"] == "A_B"
    assert client.get("/api/applications/search?q=%22").status_code == 200


def test_search_empty_term_returns_nothing(client, cfg):
    _add(cfg)
    assert client.get("/api/applications/search?q=").get_json()["applications"] == []


def test_export_csv_roundtrip(client, cfg):
    a = _add(cfg)
    client.patch(f"/api/applications/{a}", json={"notes": 'a, "b"\nc'})
    r = client.get("/api/applications.csv")
    assert r.status_code == 200 and r.mimetype == "text/csv"
    assert "attachment" in r.headers["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    assert rows[0] == ["id", "created_at", "applied_at", "company", "role", "source", "posting_key",
                       "posting_url", "status", "notes", "fit_notes"]
    assert rows[1][9] == 'a, "b"\nc'


def test_config_without_tracker_section_lists_code_statuses(tmp_path):
    import yaml

    from jobarr.config import load_config

    path = tmp_path / "c.yml"
    data = yaml.safe_load(open("config.yml"))
    data["workflow"].pop("tracker_csv", None)
    data.pop("tracker", None)
    path.write_text(yaml.safe_dump(data))
    cfg = load_config(path)
    assert cfg.tracker.status_values == list(apps.STATUSES)
    data["tracker"] = {"status_values": ["", "applied"]}
    path.write_text(yaml.safe_dump(data))
    assert load_config(path).tracker.status_values == list(apps.STATUSES)


def test_same_status_patch_offers_no_undo(client, cfg):
    a = _add(cfg)
    r = client.patch(f"/api/applications/{a}", json={"status": "applied"})
    assert r.status_code == 200 and r.get_json()["event_id"] is None


def test_delete_removes_and_undo_brings_back(client, cfg):
    a = _add(cfg, key="k/1")
    r = client.delete(f"/api/applications/{a}")
    assert r.status_code == 200 and r.get_json()["event_id"]
    assert client.get("/api/applications").get_json()["applications"] == []
    u = client.post(f"/api/applications/events/{r.get_json()['event_id']}/undo")
    assert u.status_code == 200 and u.get_json()["application"]["id"] == a
    assert [x["id"] for x in client.get("/api/applications").get_json()["applications"]] == [a]


def test_delete_missing_row_404(client):
    assert client.delete("/api/applications/999").status_code == 404


def test_list_fills_missing_link_from_run(client, cfg):
    from pathlib import Path
    (Path(cfg.inbox_dir) / "p.txt").write_text(
        "# jobhub intake\n# company: Acme\n# title: SWE\n# url: https://jobs.example/7\n\nJD\n",
        encoding="utf-8")
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/p.txt",
                              company="Acme", title="SWE")
        apps.record_prepared(conn, posting_key=None, company="Acme", role="SWE", source="",
                             posting_url=None, fit_notes="", run_id=rid)
    finally:
        conn.close()
    row = client.get("/api/applications").get_json()["applications"][0]
    assert row["posting_url"] == "https://jobs.example/7"
    conn = runs.connect(cfg.runs.runs_db)
    try:
        assert apps.list_apps(conn)[0]["posting_url"] is None
    finally:
        conn.close()


def test_search_skips_closed_never_applied_but_finds_applied_then_closed(client, cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        a = apps.record_prepared(conn, posting_key="k/a", company="Zeta Never", role="X",
                                 source="", posting_url=None, fit_notes="", run_id=None)
        apps.set_status(conn, a, "closed", "tracker")
        b = apps.record_prepared(conn, posting_key="k/b", company="Zeta Sent", role="X",
                                 source="", posting_url=None, fit_notes="", run_id=None)
        apps.set_status(conn, b, "applied", "tracker")
        apps.set_status(conn, b, "closed", "tracker")
    finally:
        conn.close()
    got = client.get("/api/applications/search?q=zeta").get_json()["applications"]
    assert [r["id"] for r in got] == [b]


def test_list_links_each_row_to_its_run(client, cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt",
                              company="Acme", title="SWE Intern",
                              job={"ats": "gh", "company": "acme", "job_id": "7"})
        runs.finish_run(conn, rid, "done", fit=8)
    finally:
        conn.close()
    keyed = _add(cfg, key="gh/acme/7")
    by_name = _add(cfg, company="acme", role="swe intern", key=None)
    none = _add(cfg, company="Initech", key="k/9")
    got = {r["id"]: r["run_id"] for r in client.get("/api/applications").get_json()["applications"]}
    assert got == {keyed: rid, by_name: None, none: None}  # a board job's run is never matched by name


def test_list_does_not_link_a_different_jobs_run(client, cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/a.txt", company="Acme",
                              title="SWE Intern", job={"ats": "gh", "company": "acme", "job_id": "1"})
        runs.finish_run(conn, rid, "done", fit=6)
    finally:
        conn.close()
    one = _add(cfg, key="gh/acme/1")
    two = _add(cfg, key="gh/acme/2")
    nokey = _add(cfg, company="Other", role="Role")
    got = {r["id"]: r["run_id"] for r in client.get("/api/applications").get_json()["applications"]}
    assert got == {one: rid, two: None, nokey: None}
