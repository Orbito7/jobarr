"""jobarr.memory_routing: which facts a run's memory.md gets."""

from __future__ import annotations

from jobarr import memory, memory_routing as mr


def F(i, topic, fact):
    return {"id": i, "topic": topic, "fact": fact, "source": "seed",
            "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00",
            "archived": 0}


FACTS = [
    F(1, "eligibility", "Authorised to work in Germany."),
    F(2, "languages", "Writes Python daily."),
    F(3, "cloud", "No AWS experience."),
    F(4, "testing", "Uses pytest and Cypress."),
    F(5, "ai", "Uses Claude Code daily."),
    F(6, "data", "Knows SQL and Postgres."),
    F(7, "it", "Did hardware troubleshooting for 2 years."),
    F(8, "answers", "Q: Why do you want to work at Acme? A: Likes their climate mission."),
    F(9, "answers", "Q: What is your notice period? A: Two weeks."),
    F(10, "other", "Volunteers teaching kids chess on weekends."),
    F(11, "letter-prefs", "Prefers short cover letters."),
]


def ids(sel):
    return [f["id"] for f in sel]


def test_core_always_even_with_unrelated_job():
    sel = mr.select(FACTS, jd_text="We need a barista for our coffee shop.")
    assert ids(sel) == [1, 11]


def test_topic_keywords_pick_topics():
    sel = mr.select(FACTS, jd_text="Senior engineer: Python, AWS and Kubernetes. SQL a plus.")
    assert ids(sel) == [1, 2, 3, 6, 11]


def test_keyword_is_a_whole_word():
    assert mr.topics_in("we love dataflow and airports") == set()
    assert mr.topics_in("C# and .NET backend") == {"languages"}
    assert mr.topics_in("ci/cd pipelines on GCP") == {"cloud"}


def test_no_job_text_includes_all_topic_specific():
    sel = mr.select(FACTS, jd_text="")
    assert set(ids(sel)) == {1, 2, 3, 4, 5, 6, 7, 11}  # not answers, not other


def test_answers_only_with_questions_ranked_by_overlap():
    jd = "barista"
    assert 8 not in ids(mr.select(FACTS, jd_text=jd)) and 9 not in ids(mr.select(FACTS, jd_text=jd))
    sel = mr.select(FACTS, jd_text=jd, questions=["Why do you want to work at our company?"])
    assert 8 in ids(sel) and 9 not in ids(sel)
    sel = mr.select(FACTS, jd_text=jd, questions=["What notice period do you have?"])
    assert 9 in ids(sel) and 8 not in ids(sel)


def test_answers_capped_at_top_n(monkeypatch):
    monkeypatch.setattr(mr, "MAX_ANSWERS", 2)
    facts = [F(i, "answers", f"Q: salary question {i} A: negotiable") for i in range(1, 6)]
    facts[3]["fact"] = "Q: salary expectations salary salary A: negotiable"
    sel = mr.select(facts, questions=["What are your salary expectations?"])
    assert len(sel) == 2 and 4 in ids(sel)


def test_other_needs_overlap_with_job():
    jd = "Looking for someone to teach chess and coach kids programmes."
    assert 10 in ids(mr.select(FACTS, jd_text=jd))
    assert 10 not in ids(mr.select(FACTS, jd_text="Teach maths."))  # one shared word is not enough


def test_budget_and_priority():
    big = [F(100 + i, "eligibility", "x" * 300) for i in range(3)]
    lang = [F(200 + i, "languages", "y" * 300) for i in range(3)]
    sel = mr.select(big + lang, jd_text="python", budget=2 * (300 + 40))
    assert ids(sel) == [100, 101]  # core first; the budget leaves nothing for languages
    sel = mr.select(big + lang, jd_text="python", budget=4 * 340)
    assert ids(sel) == [100, 101, 102, 200]


def test_budget_skips_a_fact_that_does_not_fit_but_takes_smaller_later_ones():
    facts = [F(1, "eligibility", "a" * 100), F(2, "languages", "b" * 500), F(3, "languages", "c" * 50)]
    sel = mr.select(facts, jd_text="python", budget=100 + 40 + 50 + 40)
    assert ids(sel) == [1, 3]


def test_default_budget_is_a_constant():
    many = [F(i, "languages", "z" * 200) for i in range(1, 100)]
    sel = mr.select(many, jd_text="python")
    assert sum(len(f["fact"]) + 40 for f in sel) <= mr.MEMORY_BUDGET
    assert len(sel) == mr.MEMORY_BUDGET // 240


def test_change_request_keeps_mentioned_facts():
    cr = "Please mention my chess volunteers work, and fix m3"
    sel = mr.select(FACTS, jd_text="barista", change_request=cr)
    assert {10, 3} <= set(ids(sel))


def test_change_request_topic_keyword_pulls_topic():
    sel = mr.select(FACTS, jd_text="barista", change_request="emphasise my testing background")
    assert 4 in ids(sel)


def test_render_header_counts_omitted():
    md = mr.render(FACTS, "2026-12-08", jd_text="barista")
    assert "Relevant subset" in md and "2 facts shown, 9 omitted" in md
    assert "Authorised to work in Germany." in md and "Writes Python" not in md
    assert "[m1," in md  # ids stay


def test_render_no_header_when_all_included():
    md = mr.render(FACTS[:1], "2026-12-08", jd_text="")
    assert "Relevant subset" not in md


def test_render_empty_subset_says_no_facts():
    md = mr.render([F(2, "languages", "Writes Python.")], "2026-12-08", jd_text="barista")
    assert "No facts yet." in md and "1 omitted" in md


def test_output_in_input_order():
    sel = mr.select(list(reversed(FACTS)), jd_text="python aws")
    assert ids(sel) == sorted(ids(sel), reverse=True)


def test_topics_include_answers():
    assert "answers" in memory.TOPICS
