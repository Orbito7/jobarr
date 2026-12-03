"""The files each run is given (profile.json, letter template, master, footer image) and how a
run's footer is decided."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from jobarr import followups, profile, resume_tex, run_queue, runfiles, runs
from tests.conftest import JORDAN, with_adapter
from tests.resume_fakes import SAMPLE_FOOTER_ALIAS, sample_marked, sample_unmarked

TEMPLATE = (
    "\\begin{document}\n\n"
    "\\textbf{CANDIDATE NAME}\\\\\n"
    "CANDIDATE CONTACT\n\n"
    "DATE\n\n"
    "Dear GREETING NAME,\n\n"
    "Sincerely,\\\\\n"
    "CANDIDATE NAME\\\\\n"
    "CANDIDATE SIGNOFF\n\n"
    "\\end{document}\n"
)


def test_profile_json_has_the_fields_and_footer():
    text = runfiles.profile_json(JORDAN, True)
    assert text.endswith("\n") and text.startswith("{\n  ")
    data = json.loads(text)
    assert list(data) == list(profile.FIELDS) + ["footer"]
    assert data["full_name"] == "Jordan Avery" and data["links"] == JORDAN["links"]
    assert data["footer"] is True
    assert json.loads(runfiles.profile_json(JORDAN, False))["footer"] is False


def test_letter_template_fills_the_placeholders():
    out = runfiles.letter_template(TEMPLATE, JORDAN)
    assert out.count("Jordan Avery") == 2
    assert "jordan.avery@example.com \\textbar{} 555-010-0199" in out
    assert "\\\\\nExample University Computer Science\n" in out
    assert "CANDIDATE" not in out
    assert "DATE" in out and "GREETING NAME" in out  # the agent's placeholders stay


def test_letter_template_without_phone_or_signoff():
    out = runfiles.letter_template(TEMPLATE, {**JORDAN, "phone": "", "signoff": ""})
    assert "jordan.avery@example.com\n" in out and "textbar" not in out
    assert "Sincerely,\\\\\nJordan Avery\n\n" in out
    assert "CANDIDATE" not in out and "Example University" not in out


def test_letter_template_escapes():
    out = runfiles.letter_template(TEMPLATE, {**JORDAN, "full_name": "A&B", "signoff": "R&D_1"})
    assert "A\\&B" in out and "R\\&D\\_1" in out


def _cfg_with_template(cfg, text=TEMPLATE):
    d = __import__("pathlib").Path(cfg.repo_path) / "prompts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "letter-template.tex").write_text(text, encoding="utf-8")


def _image(cfg):
    path = profile.footer_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"png")


@pytest.fixture
def footer_adapter(cfg):
    return with_adapter(cfg, "badge", f"footer_aliases = {(SAMPLE_FOOTER_ALIAS,)!r}")


def test_stage_footer_on_writes_the_image_and_the_line(cfg, footer_adapter, tmp_path):
    _image(cfg)
    _cfg_with_template(cfg)
    out = tmp_path / "out"
    out.mkdir()
    (out / SAMPLE_FOOTER_ALIAS).write_bytes(b"old")
    runfiles.stage(cfg, out, p=JORDAN, footer=True, master_tex=sample_marked())
    assert (out / "footer.png").read_bytes() == b"png"
    assert not (out / SAMPLE_FOOTER_ALIAS).exists()
    assert resume_tex.FOOTER_LINE in (out / "master.tex").read_text()
    assert json.loads((out / "profile.json").read_text())["footer"] is True
    assert "Jordan Avery" in (out / "letter-template.tex").read_text()


def test_stage_footer_off_removes_a_stale_image(cfg, footer_adapter, tmp_path):
    _image(cfg)
    out = tmp_path / "out"
    out.mkdir()
    (out / "footer.png").write_bytes(b"old")
    (out / SAMPLE_FOOTER_ALIAS).write_bytes(b"old")
    runfiles.stage(cfg, out, p=JORDAN, footer=False, master_tex=sample_marked())
    assert not (out / "footer.png").exists() and not (out / SAMPLE_FOOTER_ALIAS).exists()
    assert resume_tex.FOOTER_LINE not in (out / "master.tex").read_text()
    assert json.loads((out / "profile.json").read_text())["footer"] is False


def test_stage_master_is_filled_from_the_profile(cfg, tmp_path):
    out = tmp_path / "out"
    runfiles.stage(cfg, out, p={**JORDAN, "full_name": "Casey Lee"}, footer=False,
                   master_tex=sample_marked())
    text = (out / "master.tex").read_text()
    assert "Casey Lee" in text and "Jordan Avery" not in text


def test_stage_with_an_unmarked_master_uses_the_plugin_footer_alias(cfg, footer_adapter, tmp_path):
    _image(cfg)
    out = tmp_path / "out"
    stored = resume_tex.normalize(sample_unmarked())
    runfiles.stage(cfg, out, p=JORDAN, footer=True, master_tex=stored)
    assert (out / "master.tex").read_text() == stored
    assert f"{{{SAMPLE_FOOTER_ALIAS}}}" in stored
    assert (out / SAMPLE_FOOTER_ALIAS).read_bytes() == b"png"
    assert (out / "footer.png").read_bytes() == b"png"


def test_stage_only_writes_the_canonical_footer_without_a_plugin(cfg, tmp_path):
    _image(cfg)
    out = tmp_path / "out"
    runfiles.stage(cfg, out, p=JORDAN, footer=True, master_tex=sample_unmarked())
    assert (out / "footer.png").read_bytes() == b"png"
    assert not (out / SAMPLE_FOOTER_ALIAS).exists()


def test_stage_without_a_template_file_writes_no_letter_template(cfg, tmp_path):
    out = tmp_path / "out"
    runfiles.stage(cfg, out, p=JORDAN, footer=False, master_tex=None)
    assert (out / "profile.json").exists() and not (out / "letter-template.tex").exists()
    assert not (out / "master.tex").exists()


@pytest.mark.parametrize("image,ats,loaded,asked,default,want", [
    (False, "strict", True, False, False, True),   # the adapter requires it, image or not
    (False, None, False, True, True, False),       # no image, no such adapter: no footer
    (True, "strict", True, False, False, True),    # the adapter requires it: always
    (True, None, False, True, False, True),        # asked wins over the default
    (True, None, False, False, True, False),
    (True, None, False, None, True, True),         # default
    (True, None, False, None, False, False),
    (True, "strict", False, None, False, False),   # adapter not loaded: not special
])
def test_footer_for(cfg, image, ats, loaded, asked, default, want):
    from jobarr import settings
    if loaded:
        with_adapter(cfg, "strict", "requires_footer = True")
    if image:
        _image(cfg)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        settings.set_bool(conn, settings.FOOTER_DEFAULT, default)
        assert run_queue.footer_for(cfg, conn, job_ats=ats, asked=asked) is want
    finally:
        conn.close()


def test_footer_required_by_the_adapter(cfg):
    with_adapter(cfg, "strict", "requires_footer = True")
    with_adapter(cfg, "relaxed")
    conn = runs.connect(cfg.runs.runs_db)
    try:
        assert run_queue.footer_for(cfg, conn, job_ats="strict", asked=False) is True
        assert run_queue.footer_for(cfg, conn, job_ats="relaxed", asked=False) is False
    finally:
        conn.close()


def test_source_notes_written_and_removed(cfg, tmp_path):
    out = tmp_path / "out"
    runfiles.stage(cfg, out, p=JORDAN, footer=False, master_tex=None, notes="Say hello.")
    assert (out / "source-notes.md").read_text(encoding="utf-8") == "Say hello.\n"
    runfiles.stage(cfg, out, p=JORDAN, footer=False, master_tex=None, notes=None)
    assert not (out / "source-notes.md").exists()  # a stale copy never reaches a run
    runfiles.stage(cfg, out, p=JORDAN, footer=False, master_tex=None, notes="  ")
    assert not (out / "source-notes.md").exists()


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


def _done_parent(cfg, conn, footer):
    rel = "jobs/inbox/p.txt"
    pid = runs.create_run(conn, kind="apply", inbox_relpath=rel, company="Acme", title="SWE",
                          footer=footer)
    runs.claim_next(conn)
    runs.finish_run(conn, pid, "done", fit=7)
    d = __import__("pathlib").Path(cfg.runs.runs_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{pid}.result.json").write_text(json.dumps({
        "status": "done", "fit": 7, "folder": "out/p", "resume_pdf": "R.pdf", "cover_pdf": "C.pdf",
        "questions": ["Q1?"], "tracker_row": {"company": "Acme", "role": "SWE"}}), encoding="utf-8")
    return pid


@pytest.mark.parametrize("parent,want", [(True, 1), (False, 0), (None, 1)])
def test_revise_copies_the_parents_footer(cfg, conn, with_profile, parent, want):
    # parent None is a run from before the choice: it had the footer
    pid = _done_parent(cfg, conn, parent)
    rid = followups.queue_answers(cfg, conn, pid, ["yes"])
    assert runs.get_run(conn, rid)["footer"] == want


def test_runs_table_gains_footer_on_an_old_database(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, batch_id TEXT, kind TEXT NOT NULL,"
                " inbox_relpath TEXT NOT NULL, out_folder TEXT NOT NULL, company TEXT NOT NULL"
                " DEFAULT '', title TEXT NOT NULL DEFAULT '', job_ats TEXT, job_company TEXT,"
                " job_id TEXT, force INTEGER NOT NULL DEFAULT 0, answers_json TEXT, parent_id"
                " INTEGER, status TEXT NOT NULL, fit INTEGER, error TEXT, created_at TEXT NOT NULL,"
                " started_at TEXT, finished_at TEXT)")
    old.execute("INSERT INTO runs (kind, inbox_relpath, out_folder, status, created_at)"
                " VALUES ('apply','jobs/inbox/a.txt','out/a','done','2024-01-01')")
    old.commit()
    old.close()
    conn = runs.connect(str(path))
    try:
        assert runs.get_run(conn, 1)["footer"] is None
        rid = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/b.txt",
                              company="B", title="T", footer=False)
        assert runs.get_run(conn, rid)["footer"] == 0
    finally:
        conn.close()


SHIPPED_TEMPLATE = Path(__file__).resolve().parent.parent / "workflow" / "prompts" / "letter-template.tex"
AGENT_PLACEHOLDERS = ("DATE", "COMPANY NAME", "CITY, REGION", "ROLE TITLE (POSTING ID)",
                      "GREETING NAME", "PARAGRAPH ONE", "PARAGRAPH TWO", "PARAGRAPH THREE",
                      "PARAGRAPH FOUR")


def test_shipped_letter_template_is_filled_by_letter_template():
    out = runfiles.letter_template(SHIPPED_TEMPLATE.read_text(encoding="utf-8"), JORDAN)
    assert "CANDIDATE" not in out.split("\\begin{document}")[1]
    assert out.count("Jordan Avery") == 2
    assert "jordan.avery@example.com \\textbar{} 555-010-0199" in out
    assert "Sincerely,\\\\\nJordan Avery\\\\\nExample University Computer Science\n" in out
    for word in AGENT_PLACEHOLDERS:
        assert word in out


def test_shipped_letter_template_without_phone_or_signoff_has_no_dangling_break():
    p = dict(JORDAN, phone="", signoff="")
    out = runfiles.letter_template(SHIPPED_TEMPLATE.read_text(encoding="utf-8"), p)
    assert "CANDIDATE" not in out.split("\\begin{document}")[1]
    assert out.count("Jordan Avery") == 2
    assert "\\textbar" not in out
    assert "jordan.avery@example.com\n" in out
    assert "Sincerely,\\\\\nJordan Avery\n" in out
    for word in AGENT_PLACEHOLDERS:
        assert word in out
