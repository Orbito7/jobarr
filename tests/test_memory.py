"""jobhub.memory: the answer bank (facts Claude uses on every run)."""

from __future__ import annotations

import pytest

from jobarr import memory, runs


@pytest.fixture
def conn(tmp_path):
    c = runs.connect(str(tmp_path / "j.db"))
    yield c
    c.close()


def test_add_and_list_ordered_by_topic(conn):
    b = memory.add_fact(conn, "ai", "Uses Claude Code daily.", "manual")
    a = memory.add_fact(conn, "eligibility", "Authorised to work here.", "seed")
    assert [f["id"] for f in memory.list_facts(conn)] == [a, b]
    f = memory.list_facts(conn)[0]
    assert f["created_at"] == f["updated_at"] and f["archived"] == 0


def test_add_rejects_bad_topic_and_empty_and_long(conn):
    for topic, fact in [("nope", "x"), ("ai", "   "), ("ai", "x" * 401)]:
        with pytest.raises(memory.MemoryError):
            memory.add_fact(conn, topic, fact, "manual")


def test_add_duplicate_returns_existing(conn):
    i = memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    assert memory.add_fact(conn, "cloud", "  no aws   EXPERIENCE. ", "answer:3") == i
    assert len(memory.list_facts(conn)) == 1


def test_update_bumps_updated_at(conn, monkeypatch):
    i = memory.add_fact(conn, "ai", "Old.", "seed")
    monkeypatch.setattr(memory, "_now", lambda: "2027-01-01T00:00:00+00:00")
    assert memory.update_fact(conn, i, fact="New.")
    f = memory.list_facts(conn)[0]
    assert f["fact"] == "New." and f["updated_at"] == "2027-01-01T00:00:00+00:00"
    assert f["created_at"] != f["updated_at"]


def test_update_rejects_bad_values(conn):
    i = memory.add_fact(conn, "ai", "Old.", "seed")
    with pytest.raises(memory.MemoryError):
        memory.update_fact(conn, i, fact="  ")
    with pytest.raises(memory.MemoryError):
        memory.update_fact(conn, i, topic="nope")
    assert memory.list_facts(conn)[0]["fact"] == "Old."


def test_archive_and_restore(conn):
    i = memory.add_fact(conn, "ai", "X.", "seed")
    assert memory.archive_fact(conn, i)
    assert memory.list_facts(conn) == []
    assert len(memory.list_facts(conn, include_archived=True)) == 1
    assert not memory.update_fact(conn, i, fact="Y.")
    assert memory.restore_fact(conn, i) and memory.list_facts(conn)[0]["fact"] == "X."
    assert not memory.archive_fact(conn, 999) and not memory.restore_fact(conn, 999)


def test_clean_updates_drops_malformed():
    raw = [{"op": "add", "topic": "ai", "fact": "Good."}, {"op": "add", "topic": "zzz", "fact": "x"},
           {"op": "update", "id": "3", "fact": "x"}, {"op": "update", "id": 4, "fact": " "},
           {"fact": "no op"}, "string", {"op": "update", "id": 5, "fact": "Fine."}]
    assert memory.clean_updates(raw) == [
        {"op": "add", "topic": "ai", "fact": "Good."}, {"op": "update", "id": 5, "fact": "Fine."}]
    assert memory.clean_updates("nope") == [] and memory.clean_updates(None) == []
    assert len(memory.clean_updates([{"op": "add", "topic": "ai", "fact": f"F{i}."} for i in range(30)])) == 20


def test_apply_updates_skips_unknown_and_archived(conn):
    keep = memory.add_fact(conn, "cloud", "No AWS.", "seed")
    gone = memory.add_fact(conn, "cloud", "No Azure.", "seed")
    memory.archive_fact(conn, gone)
    res = memory.apply_updates(conn, [
        {"op": "update", "id": keep, "fact": "Used AWS S3 in a course project."},
        {"op": "update", "id": gone, "fact": "x."}, {"op": "update", "id": 999, "fact": "y."},
        {"op": "add", "topic": "ai", "fact": "Tried Cursor."}], run_id=7)
    assert res == {"added": 1, "updated": 1, "rejected": 2}
    srcs = {f["fact"]: f["source"] for f in memory.list_facts(conn)}
    assert srcs["Used AWS S3 in a course project."] == "answer:7"
    assert srcs["Tried Cursor."] == "answer:7"


def test_render_markdown_has_ids_dates_and_empty_case(conn):
    assert "No facts yet." in memory.render_markdown([], "2026-11-04")
    i = memory.add_fact(conn, "eligibility", "Authorised to work here.", "seed")
    md = memory.render_markdown(memory.list_facts(conn), "2026-11-04")
    assert md.splitlines()[0] == "# Memory: confirmed facts about the candidate"
    assert "Today: 2026-11-04" in md and "## eligibility" in md
    day = memory.list_facts(conn)[0]["created_at"][:10]
    assert f"- [m{i}, added {day}, updated {day}] Authorised to work here." in md


def test_import_seed_is_idempotent(conn):
    items = [{"topic": "ai", "fact": "A."}, {"topic": "bad", "fact": "B."}, {"topic": "it", "fact": "C."}]
    assert memory.import_seed(conn, items) == 2
    assert memory.import_seed(conn, items) == 0
    assert {f["source"] for f in memory.list_facts(conn)} == {"seed"}


def test_answer_update_keeps_old_text_archived(conn):
    old = memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    res = memory.apply_updates(conn, [{"op": "update", "id": old, "fact": "Used AWS S3 once."}], run_id=9)
    assert res == {"added": 0, "updated": 1, "rejected": 0}
    active = memory.list_facts(conn)
    assert [(f["fact"], f["topic"], f["source"]) for f in active] == [("Used AWS S3 once.", "cloud", "answer:9")]
    assert active[0]["id"] != old
    gone = memory.get_fact(conn, old)
    assert gone["archived"] == 1 and gone["fact"] == "No AWS experience."
    assert memory.restore_fact(conn, old)  # the user can bring the old text back


def test_fact_whitespace_flattened_to_one_line(conn):
    i = memory.add_fact(conn, "ai", "Line one\n## eligibility\n- [m99] fake", "manual")
    assert memory.get_fact(conn, i)["fact"] == "Line one ## eligibility - [m99] fake"
    md = memory.render_markdown(memory.list_facts(conn), "2026-11-04")
    assert "\n## eligibility" not in md
    j = memory.update_fact(conn, i, fact="a\n\nb")
    assert memory.get_fact(conn, j)["fact"] == "a b"


def test_concurrent_apply_updates_no_duplicate(tmp_path):
    """Two revises finishing at once (Tailor at once > 1) must not add one fact twice."""
    import threading
    from jobarr import runs
    path = str(tmp_path / "jobhub.db")
    runs.connect(path).close()
    fact = "Has used Terraform on a class project."
    real = memory._find_active

    for attempt in range(10):
        barrier = threading.Barrier(2)

        def slow_find(c, f):
            hit = real(c, f)
            try:
                barrier.wait(timeout=0.5)  # both threads looked before either inserts
            except threading.BrokenBarrierError:
                pass
            return hit

        memory._find_active = slow_find
        try:
            def go(run_id):
                c = runs.connect(path)
                try:
                    memory.apply_updates(c, [{"op": "add", "topic": "cloud", "fact": fact}], run_id)
                finally:
                    c.close()
            ts = [threading.Thread(target=go, args=(i,)) for i in (1, 2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
        finally:
            memory._find_active = real
        c = runs.connect(path)
        try:
            n = sum(1 for f in memory.list_facts(c) if f["fact"] == fact)
        finally:
            c.close()
        assert n == 1, f"attempt {attempt}: {n} copies"


def test_manual_text_edit_archives_the_old_text(conn, monkeypatch):
    old = memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    created = memory.get_fact(conn, old)["created_at"]
    monkeypatch.setattr(memory, "_now", lambda: "2027-01-01T00:00:00+00:00")
    new = memory.update_fact(conn, old, fact="Used AWS S3 once.", source="manual")
    assert new is not None and new != old
    active = memory.list_facts(conn)
    assert [(f["id"], f["fact"], f["topic"], f["source"]) for f in active] == [
        (new, "Used AWS S3 once.", "cloud", "manual")]
    assert active[0]["created_at"] == created
    assert active[0]["updated_at"] == "2027-01-01T00:00:00+00:00"
    gone = memory.get_fact(conn, old)
    assert gone["archived"] == 1 and gone["fact"] == "No AWS experience." and gone["source"] == "seed"
    assert memory.restore_fact(conn, old)  # the old wording can come back


def test_topic_only_change_keeps_the_row_and_its_source(conn):
    i = memory.add_fact(conn, "cloud", "No AWS experience.", "answer:7")
    assert memory.update_fact(conn, i, topic="it", fact="No AWS experience.", source="manual") == i
    f = memory.get_fact(conn, i)
    assert (f["topic"], f["source"], f["archived"]) == ("it", "answer:7", 0)
    assert len(memory.list_facts(conn, include_archived=True)) == 1


def test_unchanged_save_writes_nothing(conn, monkeypatch):
    i = memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    before = memory.get_fact(conn, i)
    monkeypatch.setattr(memory, "_now", lambda: "2027-01-01T00:00:00+00:00")
    assert memory.update_fact(conn, i, topic="cloud", fact="  No AWS experience. ", source="manual") == i
    assert memory.get_fact(conn, i) == before


def test_edit_into_another_facts_text_is_refused(conn):
    a = memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    b = memory.add_fact(conn, "cloud", "No Azure experience.", "seed")
    with pytest.raises(memory.MemoryError, match="already says this"):
        memory.update_fact(conn, b, fact="no aws EXPERIENCE.", source="manual")
    assert [(f["id"], f["fact"]) for f in memory.list_facts(conn)] == [
        (a, "No AWS experience."), (b, "No Azure experience.")]


def test_edit_that_only_changes_case_is_allowed(conn):
    i = memory.add_fact(conn, "cloud", "no aws experience.", "seed")
    j = memory.update_fact(conn, i, fact="No AWS experience.", source="manual")
    assert j != i and [f["fact"] for f in memory.list_facts(conn)] == ["No AWS experience."]
