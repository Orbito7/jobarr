"""checks.run_check: jobHunt's scripts/check.py JSON turned into warning strings."""

from __future__ import annotations

import textwrap
from pathlib import Path

from jobarr import checks


def _script(repo: Path, body: str) -> None:
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "check.py").write_text(textwrap.dedent(body))


def _printing(repo: Path, data) -> None:
    _script(repo, f"import json\nprint(json.dumps({data!r}))\n")


PROBLEMS = {
    "ok": False,
    "files": [
        {"file": "JordanResumeAcmeSWE.pdf", "kind": "resume", "pages": 2, "footer": True,
         "wrapped_skills": [], "layout": [],
         "lint": [{"kind": "dash", "text": "foo — bar", "line": 3},
                  {"kind": "number", "text": "55%", "line": 9}]},
        {"file": "JordanCoverLetterAcmeSWE.pdf", "kind": "cover", "pages": 1, "footer": True,
         "wrapped_skills": [], "layout": [], "lint": []},
    ],
}


def test_run_check_formats_problems(tmp_path):
    _printing(tmp_path, PROBLEMS)
    assert checks.run_check(str(tmp_path), "out/x") == [
        "JordanResumeAcmeSWE.pdf: 2 pages",
        "Em dash: foo — bar",
        "Number not in your resume, memory or the posting: 55%",
    ]


def test_run_check_formats_every_kind(tmp_path):
    data = {"ok": False, "files": [
        {"file": "JordanResumeA.pdf", "kind": "resume", "pages": 1, "footer": False,
         "wrapped_skills": ["DevOps & Systems"], "layout": [r"\setlength{\textheight}{9.6in}"],
         "lint": [{"kind": "phrase", "text": "leverage", "line": 2}]}]}
    _printing(tmp_path, data)
    assert checks.run_check(str(tmp_path), "out/x") == [
        "JordanResumeA.pdf: no footer image",
        "Skills line wraps: DevOps & Systems",
        r"Layout changed: \setlength{\textheight}{9.6in}",
        "Banned phrase: leverage",
    ]


def _resume(footer, **extra):
    return {"file": "JordanResumeA.pdf", "kind": "resume", "pages": 1, "footer": footer,
            "wrapped_skills": [], "layout": [], "lint": [], **extra}


def test_format_problems_footer_off_and_absent_is_quiet():
    assert checks.format_problems({"files": [_resume(False, footer_expected=False)]}) == []


def test_format_problems_footer_on_and_absent_warns():
    assert checks.format_problems({"files": [_resume(False, footer_expected=True)]}) == [
        "JordanResumeA.pdf: no footer image"]


def test_format_problems_footer_off_but_present_warns():
    assert checks.format_problems({"files": [_resume(True, footer_expected=False)]}) == [
        "JordanResumeA.pdf: footer image present, but this application has none"]


def test_format_problems_old_result_without_footer_expected_means_expected():
    assert checks.format_problems({"files": [_resume(False)]}) == ["JordanResumeA.pdf: no footer image"]
    assert checks.format_problems({"files": [_resume(True)]}) == []


def test_run_check_missing_script_is_a_warning(tmp_path, capsys):
    assert checks.run_check(str(tmp_path), "out/x") == [
        "Check could not run: scripts/check.py not found"]
    assert "check" in capsys.readouterr().err


def test_run_check_bad_json_is_a_warning(tmp_path):
    _script(tmp_path, "print('{not json')\n")
    assert checks.run_check(str(tmp_path), "out/x") == [
        "Check could not run: no readable output (exit 0)"]


def test_run_check_crash_is_a_warning(tmp_path):
    _script(tmp_path, "raise SystemExit(1)\n")
    assert checks.run_check(str(tmp_path), "out/x") == [
        "Check could not run: no readable output (exit 1)"]


def test_run_check_timeout_is_a_warning(tmp_path):
    _script(tmp_path, "import time\ntime.sleep(5)\n")
    assert checks.run_check(str(tmp_path), "out/x", timeout_s=0.2) == [
        "Check could not run: timed out after 0.2 s"]


def test_run_check_non_object_output_is_a_warning(tmp_path):
    _printing(tmp_path, [1, 2])
    assert checks.run_check(str(tmp_path), "out/x") == ["Check could not run: unexpected output"]


def test_run_check_ok_returns_empty(tmp_path):
    _printing(tmp_path, {"ok": True, "files": []})
    assert checks.run_check(str(tmp_path), "out/x") == []


def test_run_check_tool_error_is_a_warning_and_files_still_reported(tmp_path):
    _printing(tmp_path, {"ok": False, "files": [
        {"file": "JordanResumeA.pdf", "kind": "resume", "pages": None, "footer": None,
         "wrapped_skills": [], "layout": [], "lint": []}], "error": "pdfinfo not installed"})
    assert checks.run_check(str(tmp_path), "out/x") == [
        "Check could not run: pdfinfo not installed",
        "JordanResumeA.pdf: page count unknown",
        "JordanResumeA.pdf: footer not checked",
    ]


def test_run_check_cover_letter_without_footer_is_fine(tmp_path):
    _printing(tmp_path, {"ok": True, "files": [
        {"file": "JordanCoverLetterA.pdf", "kind": "cover", "pages": 1, "footer": None,
         "wrapped_skills": [], "layout": [], "lint": []}]})
    assert checks.run_check(str(tmp_path), "out/x") == []


def test_run_check_expected_pdf_not_checked_is_a_warning(tmp_path):
    _printing(tmp_path, {"ok": True, "files": [
        {"file": "JordanResumeA.pdf", "kind": "resume", "pages": 1, "footer": True,
         "wrapped_skills": [], "layout": [], "lint": []}]})
    assert checks.run_check(str(tmp_path), "out/x",
                            expect=["JordanResumeA.pdf", "Resume_Acme.pdf", None]) == [
        "Resume_Acme.pdf: not checked (the check found no PDF with that name)"]


def test_run_check_not_ok_without_details_is_a_warning(tmp_path):
    _printing(tmp_path, {"ok": False, "files": []})
    assert checks.run_check(str(tmp_path), "out/x") == [
        "Check reported a problem it did not describe"]


def _tb(tb, **extra):
    d = {"files": [{"file": "R.pdf", "kind": "resume", "pages": 1, "footer": True, "footer_expected": True,
                    **({} if tb == "absent" else {"text_bottom": tb})}]}
    d.update(extra)
    return d


def test_format_problems_empty_page_bottom():
    assert "R.pdf: the bottom 40% of the page is empty" in checks.format_problems(_tb(0.6, min_text_bottom=0.85))


def test_format_problems_no_empty_bottom_line_when_fine_or_unknown():
    for tb in (0.9, None, "absent"):
        assert not any("empty" in p for p in checks.format_problems(_tb(tb, min_text_bottom=0.85)))
    assert checks.format_problems(_tb(0.6)) == []  # old result: no threshold
