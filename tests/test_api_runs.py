"""The /api/runs* blueprint: queue, batch, log, PDFs, answers, rerun, cancel."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from jobarr import db, runs
from tests.conftest import insert_job

@pytest.fixture(autouse=True)
def _profile(request, cfg):
    """Queuing a run needs a saved Profile (not for tests marked no_profile)."""
    if request.node.get_closest_marker("no_profile") is None:
        request.getfixturevalue("with_profile")


ACME = {"ats": "greenhouse", "company": "acme", "job_id": "1"}
NOJD = {"ats": "simplify", "company": "simp", "job_id": "9"}


def _inbox_files(cfg):
    return sorted(p.name for p in Path(cfg.inbox_dir).iterdir())


def _write_inbox(cfg, name="acme-swe.txt"):
    p = Path(cfg.inbox_dir) / name
    p.write_text(
        "# jobhub intake\n# company: Acme\n# title: SWE\n# url: (none)\n\nJD\n",
        encoding="utf-8",
    )
    return f"jobs/inbox/{name}"


def _make_run(cfg, status="done", *, kind="apply", job=None, force=False, answers=None):
    rel = _write_inbox(cfg)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = runs.create_run(
            conn, kind=kind, inbox_relpath=rel, company="Acme", title="SWE",
            job=job, force=force, answers=answers,
        )
        if status != "queued":
            runs.claim_next(conn)
            if status != "running":
                runs.finish_run(conn, rid, status, fit=7 if status == "done" else None)
        return runs.get_run(conn, rid)
    finally:
        conn.close()


def _write_snapshot(cfg, run, **overrides):
    data = {
        "status": "done", "fit": 7, "folder": run["out_folder"],
        "resume_pdf": "R.pdf", "cover_pdf": "C.pdf", "questions": [],
        "tracker_row": {"company": "Acme", "role": "SWE"},
    }
    data.update(overrides)
    d = Path(cfg.runs.runs_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{run['id']}.result.json").write_text(json.dumps(data), encoding="utf-8")
    return data


def _get_db_run(cfg, rid):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return runs.get_run(conn, rid)
    finally:
        conn.close()


# ------------------------------------------------------------------ create
def test_create_run_from_job(logged_in, cfg):
    r = logged_in.post("/api/runs", json={"job": ACME})
    assert r.status_code == 201, r.get_json()
    run = r.get_json()["run"]
    assert run["status"] == "queued" and run["kind"] == "apply"
    assert run["job_ats"] == "greenhouse" and run["job_company"] == "acme"
    assert run["job_id"] == "1"
    assert run["result_available"] is False and run["answers"] is None
    assert "answers_json" not in run
    assert (Path(cfg.repo_path) / run["inbox_relpath"]).is_file()
    conn = db.read_conn(cfg.db_path)
    try:
        assert db.get_job(conn, "greenhouse", "acme", "1")["user_status"] == ""
    finally:
        conn.close()


def test_create_run_job_already_queued_409(logged_in, cfg):
    assert logged_in.post("/api/runs", json={"job": ACME}).status_code == 201
    before = _inbox_files(cfg)
    r = logged_in.post("/api/runs", json={"job": ACME})
    assert r.status_code == 409
    assert r.get_json()["error"] == "Already queued or running."
    assert _inbox_files(cfg) == before


def test_create_run_job_without_jd_409(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    before = _inbox_files(cfg)
    r = logged_in.post("/api/runs", json={"job": NOJD})
    assert r.status_code == 409
    data = r.get_json()
    assert data["ok"] is False and data["needs_paste"] is True
    assert data["job_url"] == "http://s/9"
    assert data["company"] == "Simp" and data["title"] == "Intern"
    assert _inbox_files(cfg) == before


def test_create_run_from_job_with_pasted_description(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    r = logged_in.post("/api/runs", json={"job": NOJD, "description": "  Real JD text  "})
    assert r.status_code == 201, r.get_json()
    run = r.get_json()["run"]
    assert (run["job_ats"], run["job_company"], run["job_id"]) == ("simplify", "simp", "9")
    assert "Real JD text" in (Path(cfg.repo_path) / run["inbox_relpath"]).read_text()


def test_pasted_description_is_reused(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    first = logged_in.post("/api/runs", json={"job": NOJD, "description": "Real JD"})
    rid = first.get_json()["run"]["id"]
    assert logged_in.post(f"/api/runs/{rid}/cancel").status_code == 200
    r = logged_in.post("/api/runs", json={"job": NOJD})  # no description this time
    assert r.status_code == 201, r.get_json()


def test_blank_pasted_description_rejected(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    before = _inbox_files(cfg)
    r = logged_in.post("/api/runs", json={"job": NOJD, "description": "   "})
    assert r.status_code == 400
    assert _inbox_files(cfg) == before
    conn = db.read_conn(cfg.db_path)
    try:
        raw = db.get_job(conn, "simplify", "simp", "9")["raw"] or ""
        assert "jobhub_pasted_description" not in raw
    finally:
        conn.close()


def test_create_run_unknown_job_404(logged_in):
    r = logged_in.post("/api/runs", json={"job": {**ACME, "job_id": "999"}})
    assert r.status_code == 404


def test_create_run_from_intake(logged_in, cfg):
    r = logged_in.post("/api/runs", json={"intake": {
        "company": "Beta", "title": "Data Eng", "url": "http://y", "description": "JD here",
    }})
    assert r.status_code == 201
    run = r.get_json()["run"]
    assert run["company"] == "Beta" and run["job_ats"] is None
    assert "JD here" in (Path(cfg.repo_path) / run["inbox_relpath"]).read_text()


def test_create_run_intake_needs_description(logged_in, cfg):
    before = _inbox_files(cfg)
    r = logged_in.post("/api/runs", json={"intake": {
        "company": "Beta", "title": "Data Eng", "url": "", "description": "  ",
    }})
    assert r.status_code == 400
    assert r.get_json()["error"] == "Paste the job description to apply."
    assert _inbox_files(cfg) == before


def test_create_run_from_inbox_uses_header(logged_in, cfg):
    rel = _write_inbox(cfg)
    r = logged_in.post("/api/runs", json={"inbox": rel, "force": True})
    assert r.status_code == 201
    run = r.get_json()["run"]
    assert run["company"] == "Acme" and run["title"] == "SWE"
    assert run["inbox_relpath"] == rel and run["out_folder"] == "out/acme-swe"
    assert run["force"] == 1


def test_create_run_from_inbox_without_header_uses_stem(logged_in, cfg):
    (Path(cfg.inbox_dir) / "raw-jd.txt").write_text("just a JD\n", encoding="utf-8")
    r = logged_in.post("/api/runs", json={"inbox": "jobs/inbox/raw-jd.txt"})
    assert r.status_code == 201
    run = r.get_json()["run"]
    assert run["company"] == "raw-jd" and run["title"] == "raw-jd"


def test_duplicate_inbox_rejected(logged_in, cfg):
    rel = _write_inbox(cfg)
    assert logged_in.post("/api/runs", json={"inbox": rel}).status_code == 201
    r = logged_in.post("/api/runs", json={"inbox": rel})
    assert r.status_code == 409
    assert r.get_json()["error"] == "Already queued or running."


@pytest.mark.parametrize(
    "inbox", ["../applications.csv", "jobs/inbox/missing.txt", "jobs/inbox", "", 5],
)
def test_inbox_outside_dir_rejected(logged_in, cfg, inbox):
    Path(cfg.tracker_csv).write_text("date\n", encoding="utf-8")
    r = logged_in.post("/api/runs", json={"inbox": inbox})
    assert r.status_code == 400 and r.get_json()["ok"] is False


@pytest.mark.parametrize("body", [{}, {"job": ACME, "inbox": "x"}, ["x"], {"job": "x"}])
def test_create_run_needs_exactly_one_source(logged_in, body):
    assert logged_in.post("/api/runs", json=body).status_code == 400


# ------------------------------------------------------------------- batch
def test_batch_excludes_no_jd(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    r = logged_in.post("/api/runs/batch", json={"jobs": [ACME, NOJD, ACME]})
    assert r.status_code == 201
    data = r.get_json()
    assert len(data["batch_id"]) == 8
    assert len(data["runs"]) == 1
    assert data["runs"][0]["batch_id"] == data["batch_id"]
    assert data["excluded"] == [
        {"job": NOJD, "title": "Intern", "company": "Simp",
         "reason": "no job description, use Intake", "saved": True},
        {"job": ACME, "title": "SWE Intern", "company": "Acme", "reason": "already queued"},
    ]
    listed = logged_in.get(f"/api/runs?batch={data['batch_id']}").get_json()
    assert [x["id"] for x in listed["runs"]] == [data["runs"][0]["id"]]
    assert listed["worker"]["state"] == "offline"
    assert listed["worker"]["active"] == [] and listed["worker"]["concurrency"] == 2


def _status(cfg, ats, company, job_id):
    conn = db.read_conn(cfg.db_path)
    try:
        return db.get_job(conn, ats, company, job_id)["user_status"] or ""
    finally:
        conn.close()


def test_no_jd_single_prepare_saves_job(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    r = logged_in.post("/api/runs", json={"job": NOJD})
    assert r.status_code == 409 and r.get_json()["saved"] is True
    assert _status(cfg, "simplify", "simp", "9") == "interested"


def test_batch_saves_no_jd_jobs_but_not_applied_ones(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="10",
               title="Other", url="http://s/10", raw="")
    db.update_user_status(cfg.db_path, "simplify", "simp", "10", "applied")
    other = {"ats": "simplify", "company": "simp", "job_id": "10"}
    data = logged_in.post("/api/runs/batch", json={"jobs": [NOJD, other]}).get_json()
    saved = {x["job"]["job_id"]: x["saved"] for x in data["excluded"]}
    assert saved == {"9": True, "10": False}
    assert _status(cfg, "simplify", "simp", "9") == "interested"
    assert _status(cfg, "simplify", "simp", "10") == "applied"


def test_saved_lists_starred_jobs_without_active_runs(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    db.update_user_status(cfg.db_path, "greenhouse", "acme", "1", "interested")
    db.update_user_status(cfg.db_path, "simplify", "simp", "9", "interested")
    assert logged_in.post("/api/runs", json={"job": ACME}).status_code == 201
    rows = logged_in.get("/api/saved").get_json()["rows"]
    assert [r["job_id"] for r in rows] == ["9"]
    # a feed job with a link is not asked for a paste first: Prepare tries the link
    assert rows[0]["needs_description"] is False


def test_saved_shows_job_again_after_failed_run(logged_in, cfg):
    db.update_user_status(cfg.db_path, "greenhouse", "acme", "1", "interested")
    _make_run(cfg, "failed", job=ACME)
    rows = logged_in.get("/api/saved").get_json()["rows"]
    assert [r["job_id"] for r in rows] == ["1"] and rows[0]["needs_description"] is False


@pytest.mark.no_profile
def test_saved_and_counts_without_runs_db(logged_in, cfg):
    db.update_user_status(cfg.db_path, "greenhouse", "acme", "1", "interested")
    assert not Path(cfg.runs.runs_db).exists()
    assert len(logged_in.get("/api/saved").get_json()["rows"]) == 1
    assert logged_in.get("/api/counts").get_json() == {"saved": 1, "runs_active": 0}


def test_counts_runs_active(logged_in, cfg):
    assert logged_in.post("/api/runs", json={"job": ACME}).status_code == 201
    assert logged_in.get("/api/counts").get_json() == {"saved": 0, "runs_active": 1}


def test_batch_requires_jobs_list(logged_in):
    assert logged_in.post("/api/runs/batch", json={"jobs": []}).status_code == 400


# ---------------------------------------------------------------- disabled
@pytest.mark.parametrize("path,body", [
    ("/api/runs", {"job": ACME}),
    ("/api/runs/batch", {"jobs": [ACME]}),
    ("/api/runs/1/answers", {"answers": ["x"]}),
    ("/api/runs/1/rerun", {}),
])
def test_runs_disabled_without_password(app, path, body):
    r = app.test_client().post(path, json=body)
    assert r.status_code == 503
    assert r.get_json() == {"ok": False, "error": "runs disabled: set JOBARR_PASSWORD"}


# ------------------------------------------------------------- read / log
def test_get_run_and_log(logged_in, cfg):
    run = _make_run(cfg, "running")
    d = Path(cfg.runs.runs_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{run['id']}.jsonl").write_text(
        json.dumps({"type": "system"}) + "\n"
        + json.dumps({"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Hi"}]}}) + "\n",
        encoding="utf-8",
    )
    r = logged_in.get(f"/api/runs/{run['id']}")
    data = r.get_json()
    assert data["run"]["status"] == "running" and data["result"] is None
    assert data["can_rerun"] is False and data["can_answer"] is False
    log = logged_in.get(f"/api/runs/{run['id']}/log?after=0").get_json()
    assert log == {"lines": ["Hi"], "next": 2, "done": False}
    log = logged_in.get(f"/api/runs/{run['id']}/log?after=2").get_json()
    assert log == {"lines": [], "next": 2, "done": False}


def test_get_missing_run_404(logged_in):
    assert logged_in.get("/api/runs/999").status_code == 404
    assert logged_in.get("/api/runs/999/log").status_code == 404


# ----------------------------------------------------------------- answers
def test_answers_queue_revise(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=["Used Kubernetes?", "Have a car?"])
    detail = logged_in.get(f"/api/runs/{parent['id']}").get_json()
    assert detail["can_answer"] is True and detail["run"]["result_available"] is True
    assert detail["result"]["questions"] == ["Used Kubernetes?", "Have a car?"]

    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["", ""]})
    assert r.status_code == 400
    assert r.get_json()["error"] == "Answer at least one question."
    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["x"]})
    assert r.status_code == 400

    r = logged_in.post(
        f"/api/runs/{parent['id']}/answers", json={"answers": ["yes, at X", ""]}
    )
    assert r.status_code == 201
    run = r.get_json()["run"]
    assert run["kind"] == "revise" and run["parent_id"] == parent["id"]
    assert run["inbox_relpath"] == parent["inbox_relpath"]
    assert run["job_ats"] == "greenhouse"
    assert run["answers"] == [{"question": "Used Kubernetes?", "answer": "yes, at X"}]
    row = _get_db_run(cfg, run["id"])
    assert json.loads(row["answers_json"]) == run["answers"]


def test_answers_need_done_parent(logged_in, cfg):
    parent = _make_run(cfg, "failed")
    _write_snapshot(cfg, parent, questions=["Q?"])
    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["a"]})
    assert r.status_code == 409


# ------------------------------------------------------------ rerun/cancel
def test_rerun_skipped_sets_force(logged_in, cfg):
    parent = _make_run(cfg, "skipped", job=ACME)
    assert logged_in.get(f"/api/runs/{parent['id']}").get_json()["can_rerun"] is True
    r = logged_in.post(f"/api/runs/{parent['id']}/rerun")
    assert r.status_code == 201
    run = r.get_json()["run"]
    assert run["force"] == 1 and run["kind"] == "apply"
    assert run["inbox_relpath"] == parent["inbox_relpath"]
    assert run["job_id"] == "1"


def test_rerun_failed_keeps_force_and_answers(logged_in, cfg):
    answers = [{"question": "Q?", "answer": "A"}]
    parent = _make_run(cfg, "failed", kind="revise", answers=answers)
    r = logged_in.post(f"/api/runs/{parent['id']}/rerun")
    assert r.status_code == 201
    run = r.get_json()["run"]
    assert run["force"] == 0 and run["kind"] == "revise" and run["answers"] == answers


def test_rerun_done_refused(logged_in, cfg):
    parent = _make_run(cfg, "done")
    assert logged_in.post(f"/api/runs/{parent['id']}/rerun").status_code == 409


def test_rerun_refused_when_a_newer_run_finished_in_the_same_folder(logged_in, cfg):
    old = _make_run(cfg, "failed")
    newer = _make_run(cfg, "done")
    assert old["out_folder"] == newer["out_folder"]
    detail = logged_in.get(f"/api/runs/{old['id']}").get_json()
    assert detail["can_rerun"] is False and detail["superseded_by"] == newer["id"]
    r = logged_in.post(f"/api/runs/{old['id']}/rerun")
    assert r.status_code == 409
    body = r.get_json()
    assert body["superseded_by"] == newer["id"]
    assert f"run {newer['id']}" in body["error"]
    # nothing was queued
    conn = runs.connect(cfg.runs.runs_db)
    try:
        n = conn.execute("SELECT COUNT(*) FROM runs WHERE status='queued'").fetchone()[0]
    finally:
        conn.close()
    assert n == 0


def test_rerun_allowed_when_the_newer_run_also_failed(logged_in, cfg):
    old = _make_run(cfg, "failed")
    _make_run(cfg, "failed")
    assert logged_in.get(f"/api/runs/{old['id']}").get_json()["can_rerun"] is True
    assert logged_in.post(f"/api/runs/{old['id']}/rerun").status_code == 201


def test_rerun_skipped_refused_when_another_run_finished_in_its_folder(logged_in, cfg):
    old = _make_run(cfg, "skipped")
    newer = _make_run(cfg, "done", force=True)
    r = logged_in.post(f"/api/runs/{old['id']}/rerun")
    assert r.status_code == 409 and r.get_json()["superseded_by"] == newer["id"]


def test_cancel(logged_in, cfg):
    run = _make_run(cfg, "queued")
    r = logged_in.post(f"/api/runs/{run['id']}/cancel")
    assert r.status_code == 200 and r.get_json()["run"]["status"] == "canceled"
    assert logged_in.post(f"/api/runs/{run['id']}/cancel").status_code == 409
    assert logged_in.post("/api/runs/999/cancel").status_code == 404


# ------------------------------------------------------------------- files
def _write_pdf(cfg, run, name="R.pdf"):
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_bytes(b"%PDF-1.4 fake\n")


def test_files_endpoint_serves_pdf(logged_in, cfg):
    run = _make_run(cfg, "done")
    _write_snapshot(cfg, run)
    _write_pdf(cfg, run)
    r = logged_in.get(f"/api/runs/{run['id']}/files/resume")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"
    assert r.data.startswith(b"%PDF")
    assert "attachment" not in r.headers.get("Content-Disposition", "")
    # Cover named in the snapshot but not on disk -> 404; unknown kind -> 404.
    assert logged_in.get(f"/api/runs/{run['id']}/files/cover").status_code == 404
    assert logged_in.get(f"/api/runs/{run['id']}/files/tracker").status_code == 404


def test_files_endpoint_refuses_traversal(logged_in, cfg):
    Path(cfg.tracker_csv).write_text("date\n", encoding="utf-8")
    run = _make_run(cfg, "done")
    _write_snapshot(cfg, run, resume_pdf="../../applications.csv")
    assert logged_in.get(f"/api/runs/{run['id']}/files/resume").status_code == 404


def test_files_endpoint_only_for_done_snapshot(logged_in, cfg):
    run = _make_run(cfg, "skipped")
    _write_snapshot(cfg, run, status="skipped", tracker_row=None)
    _write_pdf(cfg, run)
    assert logged_in.get(f"/api/runs/{run['id']}/files/resume").status_code == 404


def test_files_endpoint_no_snapshot(logged_in, cfg):
    run = _make_run(cfg, "done")
    _write_pdf(cfg, run)
    assert logged_in.get(f"/api/runs/{run['id']}/files/resume").status_code == 404


# -------------------------------------------------------------------- jobs
def test_jobs_rows_include_run(logged_in, cfg):
    run = logged_in.post("/api/runs", json={"job": ACME}).get_json()["run"]
    rows = logged_in.get("/api/jobs?within=all&us=all").get_json()["rows"]
    assert rows[0]["run"] == {"id": run["id"], "status": "queued", "fit": None}


@pytest.mark.no_profile
def test_jobs_rows_run_null_without_runs_db(app, cfg):
    assert not os.path.exists(cfg.runs.runs_db)
    rows = app.test_client().get("/api/jobs?within=all").get_json()["rows"]
    assert rows[0]["run"] is None
    assert not os.path.exists(cfg.runs.runs_db)


@pytest.mark.no_profile
def test_jobs_rows_run_null_when_runs_db_unopenable(app, cfg):
    Path(cfg.runs.runs_db).mkdir(parents=True)  # a directory, not a database
    r = app.test_client().get("/api/jobs?within=all")
    assert r.status_code == 200
    assert r.get_json()["rows"][0]["run"] is None


# ------------------------------------------------------------- fix round 1
def test_concurrent_job_posts_queue_one_run(authed_app, cfg, monkeypatch):
    import threading
    import time

    from jobarr import run_queue

    real = run_queue.extract_jd

    def slow_extract(row, c):
        time.sleep(0.3)
        return real(row, c)

    monkeypatch.setattr(run_queue, "extract_jd", slow_extract)
    clients = []
    for _ in range(2):
        c = authed_app.test_client()
        assert c.post("/api/login", json={"password": "pw"}).status_code == 200
        clients.append(c)
    codes = []
    barrier = threading.Barrier(2)

    def go(c):
        barrier.wait()
        codes.append(c.post("/api/runs", json={"job": ACME}).status_code)

    threads = [threading.Thread(target=go, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [201, 409]
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rows = runs.list_runs(conn)
    finally:
        conn.close()
    assert len(rows) == 1
    assert _inbox_files(cfg) == [Path(rows[0]["inbox_relpath"]).name]


def _fail_create_run(monkeypatch):
    def boom(*a, **k):
        raise runs.DuplicateRun("x")

    monkeypatch.setattr(runs, "create_run", boom)


def test_create_run_failure_removes_inbox_and_keeps_status(logged_in, cfg, monkeypatch):
    _fail_create_run(monkeypatch)
    r = logged_in.post("/api/runs", json={"job": ACME})
    assert r.status_code == 409
    assert _inbox_files(cfg) == []
    conn = db.read_conn(cfg.db_path)
    try:
        assert db.get_job(conn, "greenhouse", "acme", "1")["user_status"] == ""
    finally:
        conn.close()
    r = logged_in.post("/api/runs", json={"intake": {
        "company": "Beta", "title": "Data Eng", "url": "", "description": "JD",
    }})
    assert r.status_code == 409
    assert _inbox_files(cfg) == []


def test_batch_create_run_failure_removes_inbox(logged_in, cfg, monkeypatch):
    _fail_create_run(monkeypatch)
    r = logged_in.post("/api/runs/batch", json={"jobs": [ACME]})
    assert r.status_code == 201
    data = r.get_json()
    assert data["runs"] == [] and data["excluded"][0]["reason"] == "already queued"
    assert _inbox_files(cfg) == []


@pytest.mark.parametrize("bad", [
    {"questions": [1, 2]},
    {"fit": "high"},
    {"folder": "out/elsewhere"},
])
def test_invalid_snapshot_is_no_result(logged_in, cfg, bad):
    parent = _make_run(cfg, "done")
    _write_snapshot(cfg, parent, **{"questions": ["Q1?", "Q2?"], **bad})
    detail = logged_in.get(f"/api/runs/{parent['id']}").get_json()
    assert detail["result"] is None and detail["can_answer"] is False
    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["a", "b"]})
    assert r.status_code == 409
    assert r.get_json()["error"] == "This run's result could not be read."


def test_files_endpoint_refuses_symlink_out_of_folder(logged_in, cfg, tmp_path):
    run = _make_run(cfg, "done")
    _write_snapshot(cfg, run)
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"%PDF-1.4 secret\n")
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "R.pdf").symlink_to(secret)
    assert logged_in.get(f"/api/runs/{run['id']}/files/resume").status_code == 404


# ----------------------------------------------------------- already done
def _finish(cfg, rid, status="done"):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        conn.execute("UPDATE runs SET status=? WHERE id=?", (status, rid))
    finally:
        conn.close()


def test_create_run_job_already_done_409_without_force(logged_in, cfg):
    rid = logged_in.post("/api/runs", json={"job": ACME}).get_json()["run"]["id"]
    _finish(cfg, rid)
    before = _inbox_files(cfg)
    r = logged_in.post("/api/runs", json={"job": ACME})
    assert r.status_code == 409
    assert r.get_json() == {
        "ok": False, "already_done": True, "run_id": rid,
        "error": f"Already applied (run {rid}). Send force to apply again.",
    }
    assert _inbox_files(cfg) == before
    r = logged_in.post("/api/runs", json={"job": ACME, "force": True})
    assert r.status_code == 201
    assert r.get_json()["run"]["force"] == 1


def test_create_run_job_done_then_failed_revise_still_409(logged_in, cfg):
    rid = logged_in.post("/api/runs", json={"job": ACME}).get_json()["run"]["id"]
    _finish(cfg, rid)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        parent = runs.get_run(conn, rid)
        rev = runs.create_run(conn, kind="revise", inbox_relpath=parent["inbox_relpath"],
                              company="Acme", title="SWE", job=ACME, parent_id=rid,
                              answers=[])
        conn.execute("UPDATE runs SET status='failed' WHERE id=?", (rev,))
    finally:
        conn.close()
    r = logged_in.post("/api/runs", json={"job": ACME})
    assert r.status_code == 409 and r.get_json()["already_done"] is True


def test_create_run_job_after_skipped_is_allowed(logged_in, cfg):
    rid = logged_in.post("/api/runs", json={"job": ACME}).get_json()["run"]["id"]
    _finish(cfg, rid, "skipped")
    assert logged_in.post("/api/runs", json={"job": ACME}).status_code == 201


def test_batch_excludes_already_done_unless_force(logged_in, cfg):
    rid = logged_in.post("/api/runs", json={"job": ACME}).get_json()["run"]["id"]
    _finish(cfg, rid)
    data = logged_in.post("/api/runs/batch", json={"jobs": [ACME]}).get_json()
    assert data["runs"] == []
    assert data["excluded"] == [
        {"job": ACME, "title": "SWE Intern", "company": "Acme", "reason": "already done"}]
    data = logged_in.post("/api/runs/batch", json={"jobs": [ACME], "force": True}).get_json()
    assert len(data["runs"]) == 1 and data["excluded"] == []


# -------------------------------------------------------------- superseded
def test_superseded_run_cannot_be_answered(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=["Used Kubernetes?"])
    detail = logged_in.get(f"/api/runs/{parent['id']}").get_json()
    assert detail["superseded_by"] is None and detail["can_answer"] is True

    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["yes"]})
    assert r.status_code == 201
    child = r.get_json()["run"]["id"]
    for status in ("queued", "running", "done"):
        _finish(cfg, child, status)
        detail = logged_in.get(f"/api/runs/{parent['id']}").get_json()
        assert detail["superseded_by"] == child and detail["can_answer"] is False
        r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["yes"]})
        assert r.status_code == 409
        assert r.get_json()["error"] == f"Superseded by run {child}."
    assert logged_in.get(f"/api/runs/{child}").get_json()["superseded_by"] is None


@pytest.mark.parametrize("status", ["failed", "canceled", "skipped"])
def test_failed_newer_run_does_not_supersede(logged_in, cfg, status):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=["Used Kubernetes?"])
    child = logged_in.post(f"/api/runs/{parent['id']}/answers",
                           json={"answers": ["yes"]}).get_json()["run"]["id"]
    _finish(cfg, child, status)
    detail = logged_in.get(f"/api/runs/{parent['id']}").get_json()
    assert detail["superseded_by"] is None and detail["can_answer"] is True
    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["yes"]})
    assert r.status_code == 201


def test_pasted_description_never_overwrites_unreadable_raw(logged_in, cfg):
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="not json {")
    r = logged_in.post("/api/runs", json={"job": NOJD, "description": "Real JD"})
    assert r.status_code == 201, r.get_json()
    conn = db.read_conn(cfg.db_path)
    try:
        assert db.get_job(conn, "simplify", "simp", "9")["raw"] == "not json {"
    finally:
        conn.close()


def test_runs_attention_has_label(demo, monkeypatch, with_profile):
    from tests.conftest import EXT_HEADERS as H, ext_client, run_rows, send_job
    c = ext_client(demo, monkeypatch)
    send_job(c)
    conn = runs.connect(demo.runs.runs_db)
    try:
        runs.claim_next(conn)
        runs.finish_run(conn, run_rows(demo)[0]["id"], "skipped", fit=4)
    finally:
        conn.close()
    att = c.get("/api/runs").get_json()["autopilot_attention"]
    assert [(a["label"], a["fit"]) for a in att] == [("Skipped · low fit 4/10", 4)]
    c.post("/api/ext/demo/queue/100", headers=H, json={"result": "handed_off", "error": "jobhub: x"})
    att = c.get("/api/runs").get_json()["autopilot_attention"]
    assert [(a["status"], a["label"]) for a in att] == [("held_up", "Held up: x")]


# ---- Phase 3: Looks fine on check warnings
def test_warnings_ok_route(logged_in, cfg):
    run = _make_run(cfg, "done")
    _write_snapshot(cfg, run, warnings=["R.pdf: 2 pages"])
    r = logged_in.post(f"/api/runs/{run['id']}/warnings-ok")
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    detail = logged_in.get(f"/api/runs/{run['id']}").get_json()["result"]
    assert detail["warnings"] == ["R.pdf: 2 pages"] and detail["warnings_ok"] is True


def test_warnings_ok_route_errors(logged_in, cfg):
    assert logged_in.post("/api/runs/9999/warnings-ok").status_code == 404
    run = _make_run(cfg, "done")
    _write_snapshot(cfg, run)  # no warnings
    assert logged_in.post(f"/api/runs/{run['id']}/warnings-ok").status_code == 409


# ------------------------------------------------------------------ history
def _set_user_status(cfg, value, key=ACME):
    conn = db.write_conn(cfg.db_path)
    conn.execute("UPDATE jobs SET user_status=? WHERE ats=? AND company=? AND job_id=?",
                 (value, key["ats"], key["company"], key["job_id"]))
    conn.commit()
    conn.close()


def _history(client, **params):
    data = client.get("/api/runs", query_string=params).get_json()
    return {r["id"]: r["history"] for r in data["runs"]}, data


def test_history_unfinished_job_stays_in_progress(logged_in, cfg):
    run = _make_run(cfg, "done", job=ACME)
    got, _ = _history(logged_in)
    assert got == {run["id"]: None}


@pytest.mark.parametrize("status,reason", [("applied", "applied"), ("ignored", "removed")])
def test_history_applied_or_removed_job(logged_in, cfg, status, reason):
    run = _make_run(cfg, "done", job=ACME)
    _set_user_status(cfg, status)
    got, _ = _history(logged_in)
    assert got == {run["id"]: reason}


def test_history_older_run_of_same_job(logged_in, cfg):
    old = _make_run(cfg, "failed", job=ACME)
    new = _make_run(cfg, "done", job=ACME)
    got, _ = _history(logged_in)
    assert got == {new["id"]: None, old["id"]: "older"}


def test_history_applied_wins_over_older(logged_in, cfg):
    old = _make_run(cfg, "done", job=ACME)
    new = _make_run(cfg, "done", job=ACME, kind="revise")
    _set_user_status(cfg, "applied")
    got, _ = _history(logged_in)
    assert got == {new["id"]: "applied", old["id"]: "applied"}


def test_history_runs_without_a_job_group_by_folder(logged_in, cfg):
    old = _make_run(cfg, "done")
    new = _make_run(cfg, "running")
    got, _ = _history(logged_in)
    assert got == {new["id"]: None, old["id"]: "older"}


@pytest.mark.parametrize("status,reason", [("skipped", "skipped"), ("canceled", "canceled"),
                                           ("failed", None), ("queued", None)])
def test_history_latest_run_status(logged_in, cfg, status, reason):
    run = _make_run(cfg, status, job=ACME)
    if status == "canceled":
        conn = runs.connect(cfg.runs.runs_db)
        conn.execute("UPDATE runs SET status='canceled' WHERE id=?", (run["id"],))
        conn.close()
    got, _ = _history(logged_in)
    assert got == {run["id"]: reason}


def test_runs_limit_and_has_more(logged_in, cfg):
    ids = [_make_run(cfg, "done")["id"] for _ in range(3)]
    got, data = _history(logged_in, limit=2)
    assert list(got) == ids[::-1][:2]
    assert data["has_more"] is True
    _, data = _history(logged_in, limit=3)
    assert data["has_more"] is False


# ------------------------------------------------- Profile gate and the footer choice
def _clear_profile(cfg):
    from jobarr import settings
    conn = runs.connect(cfg.runs.runs_db)
    try:
        settings.set_value(conn, "profile", None)
    finally:
        conn.close()


NO_PROFILE = "Add your resume and details first (see Home)."


def test_paste_is_refused_without_a_profile(logged_in, cfg):
    _clear_profile(cfg)
    r = logged_in.post("/api/runs", json={"intake": {
        "company": "Acme", "title": "SWE", "description": "JD"}})
    assert r.status_code == 409 and r.get_json()["error"] == NO_PROFILE
    assert r.get_json()["code"] == "profile_incomplete"
    assert _inbox_files(cfg) == []
    assert not runs.connect(cfg.runs.runs_db).execute("SELECT 1 FROM runs").fetchall()


def test_every_queueing_route_is_refused_without_a_profile(logged_in, cfg):
    parent = _make_run(cfg, "failed")
    _clear_profile(cfg)
    for url, body in (("/api/runs", {"job": ACME}), ("/api/runs", {"inbox": "jobs/inbox/x.txt"}),
                      ("/api/runs/batch", {"jobs": [ACME]}),
                      (f"/api/runs/{parent['id']}/rerun", {})):
        r = logged_in.post(url, json=body)
        assert r.status_code == 409 and r.get_json()["error"] == NO_PROFILE, url
        assert r.get_json()["code"] == "profile_incomplete", url


def test_answers_are_refused_without_a_profile(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=["Q?"])
    _clear_profile(cfg)
    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": ["a"]})
    assert r.status_code == 409 and r.get_json()["error"] == NO_PROFILE
    assert r.get_json()["code"] == "profile_incomplete"


def _upload_footer(cfg):
    from jobarr import profile
    path = profile.footer_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"png")


def test_paste_footer_choice_is_stored(logged_in, cfg):
    _upload_footer(cfg)
    body = {"company": "Acme", "title": "SWE", "description": "JD"}
    r = logged_in.post("/api/runs", json={"intake": body, "footer": True})
    assert r.status_code == 201
    assert _get_db_run(cfg, r.get_json()["run"]["id"])["footer"] == 1
    r = logged_in.post("/api/runs", json={"intake": {**body, "title": "Other"}, "footer": False})
    assert _get_db_run(cfg, r.get_json()["run"]["id"])["footer"] == 0
    r = logged_in.post("/api/runs", json={"intake": {**body, "title": "Third"}})
    assert _get_db_run(cfg, r.get_json()["run"]["id"])["footer"] == 0  # default is off


def test_footer_must_be_a_boolean(logged_in):
    r = logged_in.post("/api/runs", json={"job": ACME, "footer": "yes"})
    assert r.status_code == 400


def test_footer_follows_the_saved_default_and_missing_image(logged_in, cfg):
    logged_in.put("/api/settings", json={"footer_default": True})
    body = {"intake": {"company": "Acme", "title": "SWE", "description": "JD"}}
    r = logged_in.post("/api/runs", json=body)
    assert _get_db_run(cfg, r.get_json()["run"]["id"])["footer"] == 0  # no image uploaded
    _upload_footer(cfg)
    body["intake"]["title"] = "Again"
    r = logged_in.post("/api/runs", json=body)
    assert _get_db_run(cfg, r.get_json()["run"]["id"])["footer"] == 1


def test_rerun_copies_the_parents_footer(logged_in, cfg):
    parent = _make_run(cfg, "failed")  # footer NULL: a run from before the choice had it
    r = logged_in.post(f"/api/runs/{parent['id']}/rerun")
    assert r.status_code == 201
    assert _get_db_run(cfg, r.get_json()["run"]["id"])["footer"] == 1
    conn = runs.connect(cfg.runs.runs_db)
    try:
        conn.execute("UPDATE runs SET status='failed', footer=0 WHERE id=?",
                     (r.get_json()["run"]["id"],))
    finally:
        conn.close()
    r2 = logged_in.post(f"/api/runs/{r.get_json()['run']['id']}/rerun")
    assert r2.status_code == 201
    assert _get_db_run(cfg, r2.get_json()["run"]["id"])["footer"] == 0


# ---------------------------------------------------------- change requests
def test_change_request_queues_revise_without_questions(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=[])
    d = logged_in.get(f"/api/runs/{parent['id']}").get_json()
    assert d["can_change"] is True and d["can_answer"] is False
    r = logged_in.post(f"/api/runs/{parent['id']}/answers",
                       json={"change": "  Too much empty space.  "})
    assert r.status_code == 201, r.get_json()
    run = _get_db_run(cfg, r.get_json()["run"]["id"])
    assert run["kind"] == "revise" and run["change_request"] == "Too much empty space."
    assert json.loads(run["answers_json"]) == []


def test_change_and_answers_together(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=["Q?"])
    r = logged_in.post(f"/api/runs/{parent['id']}/answers",
                       json={"answers": ["yes"], "change": "Shorter letter"})
    assert r.status_code == 201, r.get_json()
    run = _get_db_run(cfg, r.get_json()["run"]["id"])
    assert run["change_request"] == "Shorter letter"
    assert json.loads(run["answers_json"]) == [{"question": "Q?", "answer": "yes"}]


def test_change_request_refusals(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=[])
    url = f"/api/runs/{parent['id']}/answers"
    r = logged_in.post(url, json={"change": "   "})
    assert r.status_code == 400
    assert r.get_json()["error"] == "Write what to change, or answer at least one question."
    r = logged_in.post(url, json={"change": "x" * 4001})
    assert r.status_code == 400
    assert r.get_json()["error"] == "Keep the change request under 4000 characters."
    r = logged_in.post(url, json={"change": 5})
    assert r.status_code == 400 and r.get_json()["error"] == "Send the change as text."
    failed = _make_run(cfg, "failed", job={**ACME, "job_id": "2"})
    _write_snapshot(cfg, failed, questions=[])
    r = logged_in.post(f"/api/runs/{failed['id']}/answers", json={"change": "x"})
    assert r.status_code == 409
    assert logged_in.post(url, json={"change": "one"}).status_code == 201
    r = logged_in.post(url, json={"change": "two"})
    # the queued revise already supersedes the parent, so that check answers first
    assert r.status_code == 409 and r.get_json()["error"].startswith("Superseded by run")


def test_answers_only_on_run_without_questions_keeps_old_message(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=[])
    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"answers": []})
    assert r.status_code == 409
    assert r.get_json()["error"] == "This run has no questions to answer."


def test_rerun_keeps_change_request(logged_in, cfg):
    rel = _write_inbox(cfg)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = runs.create_run(conn, kind="revise", inbox_relpath=rel, company="Acme",
                              title="SWE", answers=[], change_request="Fill the page")
        runs.claim_next(conn)
        runs.finish_run(conn, rid, "failed")
    finally:
        conn.close()
    r = logged_in.post(f"/api/runs/{rid}/rerun")
    assert r.status_code == 201, r.get_json()
    assert _get_db_run(cfg, r.get_json()["run"]["id"])["change_request"] == "Fill the page"


def test_change_request_refused_without_profile(logged_in, cfg):
    parent = _make_run(cfg, "done", job=ACME)
    _write_snapshot(cfg, parent, questions=[])
    _clear_profile(cfg)
    r = logged_in.post(f"/api/runs/{parent['id']}/answers", json={"change": "x"})
    assert r.status_code == 409 and r.get_json()["error"] == NO_PROFILE
    assert r.get_json()["code"] == "profile_incomplete"


def test_run_list_carries_posting_url(logged_in, cfg):
    run = _make_run(cfg)
    (Path(cfg.inbox_dir) / "acme-swe.txt").write_text(
        "# jobhub intake\n# company: Acme\n# title: SWE\n# url: https://jobs.example/1\n\nJD\n",
        encoding="utf-8")
    listed = logged_in.get("/api/runs").get_json()["runs"]
    assert [r["posting_url"] for r in listed] == ["https://jobs.example/1"]
    detail = logged_in.get(f"/api/runs/{run['id']}").get_json()
    assert detail["run"]["posting_url"] == "https://jobs.example/1"


# ------------------------------------------------- autopilot lists on Runs (any adapter)
def test_runs_list_shows_needs_answers(client_with_demo, cfg):
    from tests.test_autopilot import JID, SRC, _ready
    conn = runs.connect(cfg.runs.runs_db)
    try:
        run = _ready(cfg, conn)
        assert client_with_demo.get("/api/runs").get_json()["needs_answers"] == []
        _write_snapshot(cfg, run, questions=["Which project?"])
    finally:
        conn.close()
    na = client_with_demo.get("/api/runs").get_json()["needs_answers"]
    assert [(n["source"], n["job_id"], n["run_id"], n["ref"]) for n in na] == [
        (SRC, JID, run["id"], f"REF-{JID}")]


def test_runs_list_shows_autopilot_attention(client_with_demo, cfg):
    from jobarr.autopilot import set_held_up
    from tests.test_autopilot import JID, SRC, _sent
    conn = runs.connect(cfg.runs.runs_db)
    try:
        # no PDFs: with them it would be under Ready to apply instead
        run = _sent(cfg, conn, "failed")
        att = client_with_demo.get("/api/runs").get_json()["autopilot_attention"]
        assert [(a["source"], a["job_id"], a["status"]) for a in att] == [
            (SRC, JID, "tailor_failed")]
        set_held_up(conn, SRC, JID, "press Submit Application yourself", None)
    finally:
        conn.close()
    att = client_with_demo.get("/api/runs").get_json()["autopilot_attention"]
    assert [(a["job_id"], a["status"], a["last_error"]) for a in att] == [
        (JID, "held_up", "press Submit Application yourself")]
    assert att[0]["run_id"] == run["id"] and att[0]["ref"] == f"REF-{JID}"


def test_runs_list_shows_autopilot_queued(client_with_demo, cfg):
    from jobarr.autopilot import set_held_up
    from tests.test_autopilot import JID, SRC, _ready
    assert client_with_demo.get("/api/runs").get_json()["autopilot_queued"] == []
    conn = runs.connect(cfg.runs.runs_db)
    try:
        run = _ready(cfg, conn)
        got = client_with_demo.get("/api/runs").get_json()["autopilot_queued"]
        assert [(q["source"], q["job_id"], q["run_id"], q["state"], q["ref"]) for q in got] == [
            (SRC, JID, run["id"], "queued", f"REF-{JID}")]
        assert got[0]["title"] == "Data Intern" and got[0]["label"] == "Ready · queued"
        assert "url" in got[0] and "retry_at" in got[0]
        # once held up it moves to autopilot_attention
        set_held_up(conn, SRC, JID, "press Submit Application yourself", None)
    finally:
        conn.close()
    assert client_with_demo.get("/api/runs").get_json()["autopilot_queued"] == []


def test_runs_page_lists_warning_hold_as_held_up(client_with_demo, cfg):
    from tests.test_autopilot import JID, SRC, _ready
    conn = runs.connect(cfg.runs.runs_db)
    try:
        run = _ready(cfg, conn, warnings=["R.pdf: 2 pages"])
    finally:
        conn.close()
    d = client_with_demo.get("/api/runs").get_json()
    assert d["needs_answers"] == []
    assert [(a["source"], a["job_id"], a["status"], a["last_error"], a["warnings"], a["run_id"])
            for a in d["autopilot_attention"]] == [
        (SRC, JID, "held_up", "Check found problems", True, run["id"])]


def test_run_detail_carries_source_and_ref(client_with_demo, cfg):
    from tests.test_autopilot import JID, SRC, _ready
    conn = runs.connect(cfg.runs.runs_db)
    try:
        run = _ready(cfg, conn)
    finally:
        conn.close()
    got = client_with_demo.get(f"/api/runs/{run['id']}").get_json()["run"]
    assert (got["source"], got["ref"], got["posting_url"]) == (SRC, f"REF-{JID}", None)
    pasted = _make_run(cfg, "done")
    got = client_with_demo.get(f"/api/runs/{pasted['id']}").get_json()["run"]
    assert (got["source"], got["ref"]) == (None, None)


def test_list_searches_runs(logged_in, cfg):
    run = _make_run(cfg)
    assert [r["id"] for r in logged_in.get("/api/runs?q=acme").get_json()["runs"]] == [run["id"]]
    assert logged_in.get("/api/runs?q=initech").get_json()["runs"] == []


def test_runs_list_and_detail_expose_autopilot_progress(client_with_demo, cfg):
    from jobarr import autopilot
    from tests.test_autopilot import JID, SRC, _ready
    conn = runs.connect(cfg.runs.runs_db)
    try:
        run = _ready(cfg, conn)
        got = client_with_demo.get("/api/runs").get_json()["autopilot_queued"]
        assert got[0]["progress"] is None
        assert client_with_demo.get(f"/api/runs/{run['id']}").get_json()["run"]["autoapply_progress"] is None
        assert autopilot.set_progress(conn, SRC, JID, "fill", "Filled 14 of 19 fields")
    finally:
        conn.close()
    got = client_with_demo.get("/api/runs").get_json()["autopilot_queued"]
    p = got[0]["progress"]
    assert (p["step"], p["detail"]) == ("fill", "Filled 14 of 19 fields") and p["at"]
    det = client_with_demo.get(f"/api/runs/{run['id']}").get_json()["run"]["autoapply_progress"]
    assert det == p


# ------------------------------------------------------------- description
def _jd_text(cfg, run):
    return (Path(cfg.repo_path) / run["inbox_relpath"]).read_text(encoding="utf-8")


def test_get_description(logged_in, cfg):
    run = _make_run(cfg, "failed")
    d = logged_in.get(f"/api/runs/{run['id']}/description").get_json()
    assert d["text"] == "JD" and d["has_prev"] is False and d["can_edit"] is True


def test_put_description_keeps_header_and_old_text(logged_in, cfg):
    run = _make_run(cfg, "failed", job=ACME)
    r = logged_in.put(f"/api/runs/{run['id']}/description", json={"text": "  New JD\r\nline 2  "})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["text"] == "New JD\nline 2" and r.get_json()["has_prev"] is True
    now = _jd_text(cfg, run)
    assert now.startswith("# jobhub intake\n# company: Acme\n") and now.endswith("\n\nNew JD\nline 2\n")
    prev = Path(cfg.repo_path) / (run["inbox_relpath"] + ".prev")
    assert prev.read_text(encoding="utf-8").endswith("\n\nJD\n")


def test_description_edit_and_undo_follow_the_saved_jd_copy(logged_in, cfg):
    run = _make_run(cfg, "failed", job=ACME)
    saved = Path(cfg.repo_path) / run["out_folder"] / "jd.txt"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text("JD\n", encoding="utf-8")
    url = f"/api/runs/{run['id']}/description"
    assert logged_in.put(url, json={"text": "Edited"}).status_code == 200
    assert saved.read_text(encoding="utf-8") == "Edited\n"
    assert Path(str(saved) + ".prev").read_text(encoding="utf-8") == "JD\n"
    assert logged_in.post(url + "/undo").status_code == 200
    assert saved.read_text(encoding="utf-8") == "JD\n"
    assert logged_in.post(url + "/undo").status_code == 200  # undo is undoable
    assert saved.read_text(encoding="utf-8") == "Edited\n"


def test_description_edit_does_not_create_a_missing_saved_copy(logged_in, cfg):
    run = _make_run(cfg, "failed", job=ACME)
    assert logged_in.put(f"/api/runs/{run['id']}/description", json={"text": "Edited"}).status_code == 200
    assert not (Path(cfg.repo_path) / run["out_folder"] / "jd.txt").exists()


def test_put_description_updates_the_jobs_pasted_cache(logged_in, cfg):
    from jobarr import jd
    run = _make_run(cfg, "failed", job=ACME)
    logged_in.put(f"/api/runs/{run['id']}/description", json={"text": "Fresh"})
    conn = db.read_conn(cfg.db_path)
    try:
        raw = json.loads(db.get_job(conn, "greenhouse", "acme", "1")["raw"])
    finally:
        conn.close()
    assert raw[jd.PASTED_KEY] == "Fresh"


def test_put_description_then_retry_reads_the_edit(logged_in, cfg):
    run = _make_run(cfg, "failed", job=ACME)
    logged_in.put(f"/api/runs/{run['id']}/description", json={"text": "Fixed"})
    new = logged_in.post(f"/api/runs/{run['id']}/rerun").get_json()["run"]
    assert new["inbox_relpath"] == run["inbox_relpath"]
    assert _jd_text(cfg, new).endswith("Fixed\n")


def test_undo_description_swaps_back_and_forth(logged_in, cfg):
    run = _make_run(cfg, "failed")
    url = f"/api/runs/{run['id']}/description"
    assert logged_in.post(url + "/undo").status_code == 409  # nothing to restore yet
    logged_in.put(url, json={"text": "Second"})
    assert logged_in.post(url + "/undo").get_json()["text"] == "JD"
    assert logged_in.get(url).get_json()["text"] == "JD"
    assert logged_in.post(url + "/undo").get_json()["text"] == "Second"


@pytest.mark.parametrize("body", [{}, {"text": ""}, {"text": "   "}, {"text": 5}, None])
def test_put_description_rejects_empty(logged_in, cfg, body):
    run = _make_run(cfg, "failed")
    assert logged_in.put(f"/api/runs/{run['id']}/description", json=body).status_code == 400
    assert _jd_text(cfg, run).endswith("\n\nJD\n")


def test_put_description_size_cap(logged_in, cfg):
    run = _make_run(cfg, "failed")
    r = logged_in.put(f"/api/runs/{run['id']}/description", json={"text": "x" * 100_001})
    assert r.status_code == 413


@pytest.mark.parametrize("status", ["queued", "running"])
def test_put_description_refused_while_active(logged_in, cfg, status):
    run = _make_run(cfg, status)
    r = logged_in.put(f"/api/runs/{run['id']}/description", json={"text": "New"})
    assert r.status_code == 409
    assert logged_in.post(f"/api/runs/{run['id']}/description/undo").status_code == 409
    assert _jd_text(cfg, run).endswith("\n\nJD\n")


def test_description_unknown_run_and_missing_file(logged_in, cfg):
    assert logged_in.get("/api/runs/999/description").status_code == 404
    run = _make_run(cfg, "failed")
    (Path(cfg.repo_path) / run["inbox_relpath"]).unlink()
    assert logged_in.put(f"/api/runs/{run['id']}/description", json={"text": "x"}).status_code == 404


def test_create_run_reports_why_fetch_failed(logged_in, cfg, monkeypatch):
    from jobarr import jd_fetch
    monkeypatch.setattr(jd_fetch, "_fetch_page", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(jd_fetch.socket, "getaddrinfo", lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", port))])
    insert_job(cfg, ats="simplify", company="simp", company_name="Simp", job_id="9",
               title="Intern", url="http://s/9", raw="")
    r = logged_in.post("/api/runs", json={"job": NOJD})
    assert r.status_code == 409 and r.get_json()["reason"] == "The posting could not be fetched"


def test_cancel_running_run_is_asked_to_stop(logged_in, cfg):
    run = _make_run(cfg, "running")
    r = logged_in.post(f"/api/runs/{run['id']}/cancel")
    assert r.status_code == 202
    body = r.get_json()
    assert body["stopping"] is True and body["run"]["status"] == "running"
    first = body["run"]["cancel_requested_at"]
    assert first
    again = logged_in.post(f"/api/runs/{run['id']}/cancel")  # idempotent
    assert again.status_code == 202 and again.get_json()["run"]["cancel_requested_at"] == first
    assert logged_in.get(f"/api/runs/{run['id']}").get_json()["run"]["status"] == "running"


@pytest.mark.parametrize("status", ["done", "failed", "skipped", "canceled"])
def test_cancel_finished_run_is_409(logged_in, cfg, status):
    run = _make_run(cfg, status)
    assert logged_in.post(f"/api/runs/{run['id']}/cancel").status_code == 409


def test_cancel_unknown_run_404(logged_in):
    assert logged_in.post("/api/runs/9999/cancel").status_code == 404


# ---------------------------------------------------------------- remove from Runs (archive)
def _ids(logged_in, query=""):
    return [r["id"] for r in logged_in.get("/api/runs" + query).get_json()["runs"]]


def test_archive_failed_run_hides_it_and_undo_restores(logged_in, cfg):
    run = _make_run(cfg, "failed")
    res = logged_in.post(f"/api/runs/{run['id']}/archive")
    assert res.status_code == 200
    body = res.get_json()
    assert body["run"]["archived_at"] and body["undo"] == f"/api/runs/{run['id']}/unarchive"
    assert _ids(logged_in) == []
    assert _ids(logged_in, "?archived=1") == [run["id"]]
    # the run itself still opens, and its files are not touched
    assert logged_in.get(f"/api/runs/{run['id']}").status_code == 200
    assert logged_in.post(body["undo"]).status_code == 200
    assert _ids(logged_in) == [run["id"]]
    assert _ids(logged_in, "?archived=1") == []


@pytest.mark.parametrize("status", ["canceled", "skipped"])
def test_archive_canceled_and_skipped(logged_in, cfg, status):
    run = _make_run(cfg, status)
    assert logged_in.post(f"/api/runs/{run['id']}/archive").status_code == 200


@pytest.mark.parametrize("status", ["queued", "running"])
def test_archive_active_run_409_tells_to_cancel(logged_in, cfg, status):
    run = _make_run(cfg, status)
    res = logged_in.post(f"/api/runs/{run['id']}/archive")
    assert res.status_code == 409 and res.get_json()["error"]
    assert _ids(logged_in) == [run["id"]]


def test_archive_done_run_409(logged_in, cfg):
    run = _make_run(cfg, "done")
    assert logged_in.post(f"/api/runs/{run['id']}/archive").status_code == 409
    assert _ids(logged_in) == [run["id"]]


def test_archive_twice_is_fine(logged_in, cfg):
    run = _make_run(cfg, "failed")
    assert logged_in.post(f"/api/runs/{run['id']}/archive").status_code == 200
    assert logged_in.post(f"/api/runs/{run['id']}/archive").status_code == 200
    assert logged_in.post(f"/api/runs/{run['id']}/unarchive").status_code == 200
    assert logged_in.post(f"/api/runs/{run['id']}/unarchive").status_code == 200


def test_archived_run_leaves_counts_and_search(logged_in, cfg):
    failed = _make_run(cfg, "failed")
    before = logged_in.get("/api/counts").get_json()
    run = _make_run(cfg, "queued")  # a live run stays counted
    logged_in.post(f"/api/runs/{failed['id']}/archive")
    after = logged_in.get("/api/counts").get_json()
    assert after["runs_active"] == 1
    assert {k: after[k] for k in before if k != "runs_active"} == {
        k: v for k, v in before.items() if k != "runs_active"}
    assert _ids(logged_in, "?q=Acme") == [run["id"]]


def test_archived_failed_run_no_longer_marks_the_job_failed(logged_in, cfg):
    db.update_user_status(cfg.db_path, "greenhouse", "acme", "1", "interested")
    run = _make_run(cfg, "failed", job=ACME)
    from jobarr.jobstate import job_state
    key = ("greenhouse", "acme", "1")
    conn = runs.connect(cfg.runs.runs_db)
    try:
        assert job_state(cfg, conn, key)["state"] == "failed"
        assert runs.latest_by_job(conn)[key]["id"] == run["id"]
        logged_in.post(f"/api/runs/{run['id']}/archive")
        assert job_state(cfg, conn, key)["state"] == "none"
        assert key not in runs.latest_by_job(conn)
    finally:
        conn.close()
    logged_in.post(f"/api/runs/{run['id']}/unarchive")


def test_archive_refused_when_autopilot_tracks_the_job(logged_in, cfg):
    run = _make_run(cfg, "failed", job=ACME)
    from jobarr import autopilot
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.ensure_table(conn)
        conn.execute("INSERT INTO autopilot (source, job_id, status, requested_at, updated_at)"
                     " VALUES ('greenhouse', '1', 'pending', 'x', 'x')")
    finally:
        conn.close()
    res = logged_in.post(f"/api/runs/{run['id']}/archive")
    assert res.status_code == 409
    assert logged_in.get(f"/api/runs/{run['id']}").get_json()["run"]["autopilot_tracked"] is True


def test_archive_allowed_once_autopilot_gave_up_on_the_job(logged_in, cfg):
    from jobarr import autopilot
    run = _make_run(cfg, "failed", job=ACME)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.ensure_table(conn)
        conn.execute("INSERT INTO autopilot (source, job_id, status, requested_at, updated_at)"
                     " VALUES ('greenhouse', '1', 'cancelled', 'x', 'x')")
    finally:
        conn.close()
    listed = logged_in.get("/api/runs").get_json()["runs"]
    assert [r["autopilot_tracked"] for r in listed if r["id"] == run["id"]] == [False]
    assert logged_in.post(f"/api/runs/{run['id']}/archive").status_code == 200


@pytest.mark.parametrize("value", ["applied", "ignored"])
def test_archive_allowed_when_the_job_is_applied_or_ignored_though_autopilot_is_held_up(
        logged_in, cfg, value):
    from jobarr import autopilot
    run = _make_run(cfg, "failed", job=ACME)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.ensure_table(conn)
        conn.execute("INSERT INTO autopilot (source, job_id, status, requested_at, updated_at)"
                     " VALUES ('greenhouse', '1', 'held_up', 'x', 'x')")
    finally:
        conn.close()
    db.update_user_status(cfg.db_path, "greenhouse", "acme", "1", value)
    listed = logged_in.get("/api/runs").get_json()["runs"]
    assert [r["autopilot_tracked"] for r in listed if r["id"] == run["id"]] == [False]
    assert logged_in.post(f"/api/runs/{run['id']}/archive").status_code == 200


def test_archive_skip_refused_when_an_earlier_run_is_ready(logged_in, cfg):
    _make_run(cfg, "done", job=ACME)
    skipped = _make_run(cfg, "skipped", job=ACME)
    assert logged_in.post(f"/api/runs/{skipped['id']}/archive").status_code == 409


def test_load_filters_is_cached_by_mtime_and_returns_copies(tmp_path):
    import os
    from jobarr import api
    f = tmp_path / "filters.yml"
    f.write_text("include_title: [python]\n")
    first = api.load_filters(f)
    first.include_title.append("mutated")
    assert api.load_filters(f).include_title == ["python"]
    f.write_text("include_title: [rust, go]\n")
    os.utime(f, (1, 1))  # a new mtime is a new read
    assert api.load_filters(f).include_title == ["rust", "go"]
