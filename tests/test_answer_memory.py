"""Answers the user gives become `answers` memory facts, deduped by question."""

from __future__ import annotations

from jobarr import answer_memory, freetext, memory, runs
from tests.test_freetext import _client, _make_run


def _facts(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return [f for f in memory.list_facts(conn) if f["topic"] == "answers"]
    finally:
        conn.close()


def test_distill_and_dedupe(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    assert answer_memory.remember(conn, "Why do you want to work here?", "I like robots.", "answer:1") == "added"
    assert answer_memory.remember(conn, "why do you want to work here", "I like robots.") == "same"
    assert answer_memory.remember(conn, "Why do you want to work here*", "I like the team.") == "updated"
    facts = [f for f in memory.list_facts(conn) if f["topic"] == "answers"]
    assert [f["fact"] for f in facts] == ["Q: Why do you want to work here* — A: I like the team."]
    assert facts[0]["source"] == "answer"
    conn.close()


def test_long_answer_cut_on_sentence():
    _, fact = answer_memory.distill("Tell us about a project", "One sentence here. " * 60)
    assert len(fact) <= memory.MAX_FACT and fact.endswith("here.")


def test_sensitive_skipped():
    for q, a in [("Gender identity", "x"), ("Do you consent to data processing?", "Yes"),
                 ("Any other offers or deadlines?", "x"), ("Describe a bug", "My password: hunter2"),
                 ("Describe a launch", "We launched on 2026-03-04 and it went well."), ("", "a"), ("q", " ")]:
        assert answer_memory.distill(q, a) is None, q


def test_run_page_save_remembers_only_changed(cfg, with_profile, monkeypatch):
    run = _make_run(cfg, "done")
    c = _client(cfg, monkeypatch)
    freetext.save(cfg.runs.runs_dir, run["id"], [
        {"question": "Why us?", "answer": "Claude wrote this.", "needs_user": False, "edited": False},
        {"question": "Pronouns?", "answer": "", "needs_user": True, "edited": False},
        {"question": "Best project?", "answer": "", "needs_user": True, "edited": False}])
    url = f"/api/runs/{run['id']}/application-answers"
    c.put(url, json={"answers": [{"question": "Why us?", "answer": "Claude wrote this."},
                                 {"question": "Pronouns?", "answer": "they"},
                                 {"question": "Best project?", "answer": "Jobarr, a job hub."}]})
    assert [f["fact"] for f in _facts(cfg)] == ["Q: Best project — A: Jobarr, a job hub."]
    assert _facts(cfg)[0]["source"] == f"answer:{run['id']}"
    c.put(url, json={"answers": [{"question": "Why us?", "answer": "Mine now."}]})
    assert len(_facts(cfg)) == 2
