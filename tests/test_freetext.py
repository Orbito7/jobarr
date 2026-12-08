"""Application answers: fetching and filtering a job's free-text form questions (no network),
the worker's staging and saving, and the run and extension routes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobarr import form_questions, freetext, runs, worker
from tests.conftest import EXT_HEADERS, ext_client, ready_demo_run
from tests.test_api_runs import _make_run


# --------------------------------------------------------------------- fetching
def _gh(*qs):
    return lambda url, **kw: {"questions": list(qs)}


def _q(label, ftype):
    return {"label": label, "fields": [{"name": "q_1", "type": ftype}]}


def test_greenhouse_keeps_free_text_and_drops_denied():
    get_json = _gh(
        _q("Why do you want to work at Acme?", "textarea"),
        _q("What is your expected salary?", "textarea"),
        _q("Do you know anyone who works at Acme?", "textarea"),
        _q("LinkedIn Profile", "input_text"),
        _q("Short question", "input_text"),
        _q("Tell us about a project you are especially proud of and what you learned from building it", "input_text"),
        _q("Are you authorized to work in Canada?", "multi_value_single_select"),
        {"label": "Resume/CV", "fields": [{"name": "resume", "type": "input_file"},
                                           {"name": "resume_text", "type": "textarea"}]},
        _q("Why do you want to work at Acme?", "textarea"),
    )
    out = form_questions.fetch("greenhouse", "acme", "1", get_json=get_json)
    assert [q["question"] for q in out] == [
        "Why do you want to work at Acme?",
        "Tell us about a project you are especially proud of and what you learned from building it"]


def test_greenhouse_url():
    seen = []
    form_questions.fetch("greenhouse", "acme", "42",
                         get_json=lambda url, **kw: seen.append(url) or {})
    assert seen == ["https://boards-api.greenhouse.io/v1/boards/acme/jobs/42?questions=true"]


def test_ashby_longtext_only():
    def post_json(url, payload, **kw):
        assert url.endswith("op=ApiJobPosting")
        assert payload["variables"] == {"organizationHostedJobsPageName": "acme",
                                        "jobPostingId": "abc"}
        field = lambda t, ty: {"field": {"title": t, "type": ty}, "isRequired": True}  # noqa: E731
        return {"data": {"jobPosting": {"applicationForm": {"sections": [{"fieldEntries": [
            field("Name", "String"), field("What excites you about this role?", "LongText"),
            field("Desired salary", "LongText"), field("Pick one", "ValueSelect")]}]}}}}
    out = form_questions.fetch("ashby", "acme", "abc", post_json=post_json)
    assert out == [{"question": "What excites you about this role?"}]


def test_lever_cards():
    card = {"text": "Questions", "fields": [
        {"text": "Describe a hard bug you fixed.", "type": "textarea"},
        {"text": "Current location", "type": "text"},
        {"text": "Are you OK with onsite?", "type": "dropdown"}]}
    value = json.dumps(card).replace('"', "&quot;")
    page = f'<form><input type="hidden" value="{value}" name="cards[abc][baseTemplate]"></form>'
    out = form_questions.fetch("lever", "acme", "id1", get_text=lambda url, **kw: page)
    assert out == [{"question": "Describe a hard bug you fixed."}]


def test_errors_and_unsupported_give_nothing():
    def boom(*a, **k):
        raise RuntimeError("network down")
    assert form_questions.fetch("greenhouse", "acme", "1", get_json=boom) == []
    assert form_questions.fetch("workday", "acme", "1") == []
    assert form_questions.fetch("greenhouse", "a/b", "1", get_json=boom) == []


# ---------------------------------------------------------------------- storage
def test_merge_lines_up_with_questions_and_flags_gaps():
    staged = [{"question": "A?"}, {"question": "B?"}, {"question": "C?", "edited": True}]
    written = [{"question": "a?", "answer": " Yes. "}, {"question": "B?", "answer": "x",
               "needs_user": True}, {"question": "invented", "answer": "z"}]
    out = freetext.merge(staged, written)
    assert out == [
        {"question": "A?", "answer": "Yes.", "needs_user": False, "edited": False},
        {"question": "B?", "answer": "", "needs_user": True, "edited": False},
        {"question": "C?", "answer": "", "needs_user": True, "edited": True}]


def test_fit_length_cuts_at_sentence_then_word():
    text = "First sentence here. Second sentence goes on and on."
    assert freetext.fit_length(text, 30) == "First sentence here."
    assert freetext.fit_length("word " * 20, 12) == "word word"
    assert freetext.fit_length("short", 100) == "short"


# ----------------------------------------------------------------------- worker
def _run(cfg, kind="apply", **kw):
    row = _make_run(cfg, "done", kind=kind, **kw)
    return row


def test_stage_and_save_for_apply(cfg, monkeypatch):
    run = _make_run(cfg, "running", job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    monkeypatch.setattr(worker.form_questions, "fetch",
                        lambda *a, **k: [{"question": "Why us?"}, {"question": "Tell a story."}])
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    (out / freetext.ANSWERS_FILE).write_text("stale")
    staged = worker._stage_form_questions(cfg, run, out)
    assert [s["question"] for s in staged] == ["Why us?", "Tell a story."]
    assert not (out / freetext.ANSWERS_FILE).exists()
    assert json.loads((out / freetext.QUESTIONS_FILE).read_text())[0]["question"] == "Why us?"
    (out / freetext.ANSWERS_FILE).write_text(json.dumps([
        {"question": "Why us?", "answer": "Because.", "needs_user": False}]))
    worker._save_form_answers(cfg, run, out, staged)
    saved = freetext.load(cfg.runs.runs_dir, run["id"])
    assert [(s["answer"], s["needs_user"]) for s in saved] == [("Because.", False), ("", True)]


def test_no_questions_stages_nothing_and_never_fails(cfg, monkeypatch):
    run = _make_run(cfg, "running", job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    monkeypatch.setattr(worker.form_questions, "fetch", lambda *a, **k: [])
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    assert worker._stage_form_questions(cfg, run, out) == []
    assert not (out / freetext.QUESTIONS_FILE).exists()
    worker._save_form_answers(cfg, run, out, [])
    assert freetext.load(cfg.runs.runs_dir, run["id"]) is None


def test_paste_run_without_job_fetches_nothing(cfg, monkeypatch):
    run = _make_run(cfg, "running")
    monkeypatch.setattr(worker.form_questions, "fetch",
                        lambda *a, **k: pytest.fail("no job, no fetch"))
    out = Path(cfg.repo_path) / run["out_folder"]
    assert worker._stage_form_questions(cfg, run, out) == []


def test_revise_starts_from_previous_answers_and_keeps_them(cfg):
    first = _make_run(cfg, "done", job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    freetext.save(cfg.runs.runs_dir, first["id"], [
        {"question": "Why us?", "answer": "Mine.", "needs_user": False, "edited": True}])
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = runs.create_run(conn, kind="revise", inbox_relpath=first["inbox_relpath"],
                              company="Acme", title="SWE",
                              job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
        revise = runs.claim_next(conn)
    finally:
        conn.close()
    assert revise["id"] == rid and revise["out_folder"] == first["out_folder"]
    out = Path(cfg.repo_path) / revise["out_folder"]
    out.mkdir(parents=True, exist_ok=True)
    staged = worker._stage_form_questions(cfg, revise, out)
    assert staged[0]["answer"] == "Mine." and staged[0]["edited"] is True
    worker._save_form_answers(cfg, revise, out, staged)  # run wrote no file: carried forward
    assert freetext.load(cfg.runs.runs_dir, rid)[0]["answer"] == "Mine."


def test_form_questions_file_is_read_only_to_the_run():
    flags = worker.disallowed_tools()
    assert "Edit(./out/**/form-questions.json)" in flags
    assert "Write(./out/**/form-questions.json)" in flags


# --------------------------------------------------------------------- run API
def _client(cfg, monkeypatch):
    from jobarr.app import create_app
    monkeypatch.setenv("JOBHUB_PASSWORD", "pw")
    app = create_app(cfg)
    app.config["TESTING"] = True
    c = app.test_client()
    assert c.post("/api/login", json={"password": "pw"}).status_code == 200
    return c


def test_get_and_edit_answers(cfg, with_profile, monkeypatch):
    run = _make_run(cfg, "done")
    c = _client(cfg, monkeypatch)
    url = f"/api/runs/{run['id']}/application-answers"
    assert c.get(url).get_json() == {"ok": True, "answers": []}
    assert c.put(url, json={"answers": []}).status_code == 404
    freetext.save(cfg.runs.runs_dir, run["id"], [
        {"question": "Why us?", "answer": "Old.", "needs_user": False, "edited": False},
        {"question": "Offers?", "answer": "", "needs_user": True, "edited": False}])
    r = c.put(url, json={"answers": [{"question": "Why us?", "answer": " New. "},
                                     {"question": "Offers?", "answer": "None."},
                                     {"question": "Unknown", "answer": "x"}]})
    got = r.get_json()["answers"]
    assert [(a["answer"], a["needs_user"], a["edited"]) for a in got] == [
        ("New.", False, True), ("None.", False, True), ("x", False, True)]  # unknown: added
    r = c.put(url, json={"answers": [{"question": "Why us?", "answer": ""}]})
    assert r.get_json()["answers"][0]["needs_user"] is True
    assert c.put(url, json={"answers": "no"}).status_code == 400
    assert c.get("/api/runs/999/application-answers").status_code == 404


# ----------------------------------------------------------- extension route
def test_extension_answers_from_latest_done_run(demo, monkeypatch, with_profile):
    c = ext_client(demo, monkeypatch)
    url = "/api/ext/demo/answers/{}"
    run = ready_demo_run(demo, c)
    jid = run["job_id"]
    assert c.get(url.format(jid), headers=EXT_HEADERS).get_json() == {"ok": True, "answers": []}
    freetext.save(demo.runs.runs_dir, run["id"], [
        {"question": "Why us?", "answer": "Because.", "needs_user": False, "edited": False},
        {"question": "Offers?", "answer": "", "needs_user": True, "edited": False}])
    r = c.get(url.format(jid), headers=EXT_HEADERS)
    assert r.get_json() == {"ok": True, "answers": [{"question": "Why us?", "answer": "Because."}]}
    assert c.get(url.format("nope"), headers=EXT_HEADERS).get_json() == {"ok": True, "answers": []}
    assert c.get(url.format(jid)).status_code == 401
    assert c.get("/api/ext/other/answers/1", headers=EXT_HEADERS).status_code == 503
