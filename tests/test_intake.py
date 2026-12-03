"""Folder/slug creation: collision handling, never-overwrite."""

from pathlib import Path

from jobarr.intake import create_intake
from jobarr.jd import slugify


def test_slugify_lowercase_hyphenated():
    assert slugify("Blue Sky", "Cloud Infrastructure Analyst") == "blue-sky-cloud-infrastructure-analyst"
    assert slugify("Globex Imaging Ltd.", "Junior Firmware Engineer (REF-0001)") == "globex-imaging-ltd-junior-firmware-engineer-ref-0001"
    assert slugify("", "") == "job"


def test_intake_writes_file_with_header_and_jd(cfg):
    r = create_intake(cfg, "Hooli", "SWE Co-op", "https://x/y", "Real JD body.", "manual")
    p = Path(r.path)
    assert p.exists()
    text = p.read_text()
    assert "# company: Hooli" in text
    assert "# source: manual" in text
    assert "Real JD body." in text
    assert r.slug == "hooli-swe-co-op"
    assert r.relpath == "jobs/inbox/hooli-swe-co-op.txt"


def test_collision_appends_suffix_and_never_overwrites(cfg):
    first = create_intake(cfg, "Acme", "Engineer", "", "FIRST", "manual")
    second = create_intake(cfg, "Acme", "Engineer", "", "SECOND", "manual")
    third = create_intake(cfg, "Acme", "Engineer", "", "THIRD", "manual")

    assert first.slug == "acme-engineer"
    assert second.slug == "acme-engineer-2"
    assert third.slug == "acme-engineer-3"

    # The original file is untouched by later intakes.
    assert "FIRST" in Path(first.path).read_text()
    assert "SECOND" in Path(second.path).read_text()
    assert "THIRD" in Path(third.path).read_text()
    assert first.path != second.path != third.path


def test_intake_does_not_write_tracker_csv(cfg):
    create_intake(cfg, "Acme", "Engineer", "", "JD", "manual")
    # the headless run (/apply-auto) owns the tracker row; intake must not create the CSV.
    assert not Path(cfg.tracker_csv).exists()


def test_intake_logs_action(cfg):
    create_intake(cfg, "Acme", "Engineer", "", "JD", "manual")
    log = Path(cfg.log_path).read_text()
    assert "intake" in log and "acme-engineer" in log


def test_read_header_round_trips_create_intake(cfg):
    from jobarr.intake import read_header

    r = create_intake(cfg, "Acme: Labs", "SWE", "https://x/1", "# not header\nJD", "manual")
    h = read_header(r.path)
    assert h["company"] == "Acme: Labs"
    assert h["title"] == "SWE"
    assert h["url"] == "https://x/1"


def test_header_values_cannot_add_header_lines(cfg):
    from jobarr.intake import read_header

    r = create_intake(cfg, "Acme\n# title: Injected", "SWE\r\nIntern", "https://x/1", "JD", "manual")
    h = read_header(r.path)
    assert h["title"] == "SWE Intern"
    assert h["company"] == "Acme # title: Injected"


def test_read_header_no_url_and_non_intake_file(cfg, tmp_path):
    from jobarr.intake import read_header

    r = create_intake(cfg, "Acme", "SWE", "", "JD", "manual")
    assert read_header(r.path)["url"] == ""
    plain = tmp_path / "plain.txt"
    plain.write_text("Just a JD\n# company: nope\n", encoding="utf-8")
    assert read_header(str(plain)) == {}
    assert read_header(str(tmp_path / "missing.txt")) == {}


# ---- Phase 3: pasting the same JD again reuses its file
def _age(path, day="2026-01-02"):
    p = Path(path)
    p.write_text("\n".join(f"# date: {day}" if ln.startswith("# date: ") else ln
                           for ln in p.read_text().split("\n")))


def test_same_jd_reuses_file(cfg):
    first = create_intake(cfg, "Acme", "Engineer", "", "Same JD body.", "manual")
    _age(first.path)  # pasted on another day: the header differs, the JD doesn't
    before = Path(first.path).read_text()
    again = create_intake(cfg, "Acme", "Engineer", "", "Same JD body.", "manual")
    assert (again.path, again.slug, again.relpath) == (first.path, first.slug, first.relpath)
    assert Path(first.path).read_text() == before  # not rewritten
    assert sorted(p.name for p in Path(cfg.inbox_dir).glob("acme-engineer*.txt")) == ["acme-engineer.txt"]
    assert "reused=1" in Path(cfg.log_path).read_text()


def test_same_company_different_body_gets_suffix(cfg):
    create_intake(cfg, "Acme", "Engineer", "", "One JD.", "manual")
    second = create_intake(cfg, "Acme", "Engineer", "", "Another JD.", "manual")
    assert second.slug == "acme-engineer-2"


def test_whitespace_only_difference_reuses(cfg):
    first = create_intake(cfg, "Acme", "Engineer", "", "JD body\n\n", "manual")
    again = create_intake(cfg, "Acme", "Engineer", "", "  JD body  ", "manual")
    assert again.path == first.path


def test_reuse_finds_a_suffixed_file(cfg):
    create_intake(cfg, "Acme", "Engineer", "", "One JD.", "manual")
    second = create_intake(cfg, "Acme", "Engineer", "", "Another JD.", "manual")
    again = create_intake(cfg, "Acme", "Engineer", "", "Another JD.", "manual")
    assert again.slug == second.slug == "acme-engineer-2"


def test_same_body_other_title_is_new(cfg):
    first = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    other = create_intake(cfg, "Acme", "Engineer II", "", "Same JD.", "manual")
    assert other.path != first.path


def test_failed_enqueue_keeps_a_reused_file(cfg, monkeypatch):
    import pytest
    from jobarr import run_queue, runs
    first = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    again = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    assert again.reused and not first.reused

    def boom(*a, **k):
        raise runs.DuplicateRun("x")

    monkeypatch.setattr(run_queue.runs, "create_run", boom)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        with pytest.raises(runs.DuplicateRun):
            run_queue.enqueue_new_inbox(cfg, conn, again.path, created=not again.reused,
                                        kind="apply", company="Acme", title="Engineer")
    finally:
        conn.close()
    # another run may already use the reused file: a failed enqueue must not remove it
    assert Path(first.path).exists()


def _run_in(cfg, result, status):
    from jobarr import runs
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rid = runs.create_run(conn, kind="apply", inbox_relpath=result.relpath,
                              company="Acme", title="Engineer")
        if status != "queued":
            runs.claim_next(conn)
            if status != "running":
                runs.finish_run(conn, rid, status)
    finally:
        conn.close()


def test_done_run_folder_is_not_reused(cfg):
    # a re-prepare of a finished job must not recompile over the PDFs autopilot may send
    first = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    _run_in(cfg, first, "done")
    again = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    assert again.slug == "acme-engineer-2" and not again.reused


def test_active_run_folder_is_not_reused(cfg):
    first = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    _run_in(cfg, first, "running")
    assert create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual").slug == "acme-engineer-2"


def test_failed_run_folder_is_reused(cfg):
    first = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    _run_in(cfg, first, "failed")
    again = create_intake(cfg, "Acme", "Engineer", "", "Same JD.", "manual")
    assert again.path == first.path and again.reused
