"""Tests for scripts/check.py. Run from the repo root:
.venv/bin/python -m pytest -q workflow/tests/test_check.py"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import check  # noqa: E402

TODAY = "2026-11-04"


# ---- pdfinfo / pdfimages ----

def test_pages_from_pdfinfo():
    assert check.pages_from_pdfinfo("Title: x\nPages:          2\n") == 2
    assert check.pages_from_pdfinfo("Title: x\nProducer: y\n") is None


PDFIMAGES_HEADER = (
    "page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio\n"
    "--------------------------------------------------------------------------------------------\n"
)


def test_has_page1_image():
    row = "   1     0 image     600   120  rgb     3   8  image  no         9  0   150   150 12.3K 5.8%\n"
    assert check.has_page1_image(PDFIMAGES_HEADER + row) is True
    assert check.has_page1_image(PDFIMAGES_HEADER) is False
    row2 = "   2     0 image     600   120  rgb     3   8  image  no         9  0   150   150 12.3K 5.8%\n"
    assert check.has_page1_image(PDFIMAGES_HEADER + row2) is False


# ---- wrapped skills ----

SKILLS = """Jordan Avery
Technical Skills
   • Languages: Java, Python
   • DevOps & Systems: Git/GitHub, deployment workflows,
     APIs, GitHub Actions
   • Frameworks: React
Education
   Example University
"""


def test_wrapped_skills_reports_the_wrapped_label():
    assert check.wrapped_skills(SKILLS) == ["DevOps & Systems"]


def test_wrapped_skills_none_and_section_last_on_page():
    clean = "Technical Skills\n   • Languages: Java\n   • Frameworks: React\nEducation\n   Example University\n"
    assert check.wrapped_skills(clean) == []
    at_end = "Technical Skills\n   • Languages: Java\n   • Frameworks: React\n"
    assert check.wrapped_skills(at_end) == []
    page_break = "Technical Skills\n   • Languages: Java\n\n\f   • Frameworks: React\n"
    assert check.wrapped_skills(page_break) == []
    assert check.wrapped_skills("No skills here\n") == []


# ---- layout ----

MASTER = r"""% MASTER RESUME BANK comment
\documentclass[letterpaper,11pt]{article}
\usepackage{latexsym}
\usepackage{titlesec}
\addtolength{\oddsidemargin}{-0.5in}
\addtolength{\textheight}{1.0in}
\titlespacing{\section}{0pt}{6pt}{4pt}
\setlist[itemize]{leftmargin=0.15in, noitemsep, topsep=2pt}
\newcommand{\resumeSubheading}[4]{
\vspace{-1pt}\item
  \textbf{#1} & #2 \\
}
\newcommand{\resumeSubHeadingList}{\begin{itemize}[label={}]}
\begin{document}
\section{Experience}
Body text \vspace{5pt}
\end{document}
"""


def test_layout_diff_identical_and_body_ignored():
    tex = MASTER.replace("% MASTER RESUME BANK comment\n", "").replace("Body text", "Other body text \\vspace{9pt}")
    assert check.layout_diff(tex, MASTER) == []


def test_layout_diff_reports_changed_line():
    tex = MASTER.replace(r"\addtolength{\textheight}{1.0in}", r"\setlength{\textheight}{9.6in}")
    out = check.layout_diff(tex, MASTER)
    assert len(out) == 1
    assert r"\setlength{\textheight}{9.6in}" in out[0]


def test_layout_diff_reports_changed_subheading_block():
    tex = MASTER.replace(r"\vspace{-1pt}\item", r"\vspace{-4pt}\item")
    out = check.layout_diff(tex, MASTER)
    assert len(out) == 1
    assert "resumeSubheading" in out[0]


# ---- lint ----

def kinds(hits, kind):
    return [h["text"] for h in hits if h["kind"] == kind]


def test_lint_dashes():
    assert kinds(check.lint("foo — bar", "", TODAY), "dash")
    assert kinds(check.lint("foo---bar", "", TODAY), "dash")
    assert kinds(check.lint("fast – reliable", "", TODAY), "dash")
    assert kinds(check.lint("Sep 2026 -- Present", "", TODAY), "dash") == []
    assert kinds(check.lint("Sep 2026 – Present", "", TODAY), "dash") == []
    assert kinds(check.lint("2020 – 2021", "", TODAY), "dash") == []
    # number ranges are fine: "15--25 hours", "4–6 users"
    assert kinds(check.lint("Worked 15--25 hours for 4–6 users", "", TODAY), "dash") == []


def test_lint_phrases_case_insensitive():
    hits = kinds(check.lint("I Am Excited To Apply because I like leveraging tools.", "", TODAY), "phrase")
    assert "I am excited to apply" in hits
    assert "leverage" in hits


def test_lint_numbers():
    sources = "search 12K+ rows at 95%+ uptime for $10k+/month across 300+ hosts"
    text = "12K+ rows, 12,000 rows, 95% uptime, $10k saved, 300 hosts"
    assert kinds(check.lint(text, sources, TODAY), "number") == []
    bad = kinds(check.lint("cut costs 55% across 12 services", sources, TODAY), "number")
    assert bad == ["55%", "12"]
    assert kinds(check.lint("In 2027 with 7 people on 2026-11-04", sources, TODAY), "number") == []


def test_lint_hits_carry_line_numbers():
    hits = check.lint("fine\nfoo — bar\n", "", TODAY)
    assert hits[0]["line"] == 2


# ---- check_folder ----

RESUME_TEX = MASTER.replace("Body text", "Built 12K+ things")
LETTER_TEMPLATE = "\\documentclass{letter}\n\\usepackage[margin=1in]{geometry}\n\\begin{document}\nX\n\\end{document}\n"


def write_profile(out, footer=True, short_name="Jordan"):
    (out / "profile.json").write_text(json.dumps({
        "full_name": "Jordan Avery", "short_name": short_name, "email": "jordan.avery@example.com",
        "phone": "555-010-0199", "signoff": "Example University Computer Science",
        "links": ["https://example.com"], "footer": footer}))


def make_repo(tmp_path):
    out = tmp_path / "out" / "x"
    out.mkdir(parents=True)
    write_profile(out)
    # the run's filled copy of the cover-letter template
    (out / "letter-template.tex").write_text(LETTER_TEMPLATE)
    # the run's snapshot of Jobarr's live master
    (out / "master.tex").write_text(MASTER + "12K+ contracts\n")
    (out / "JordanResumeAcmeSWE.tex").write_text(RESUME_TEX)
    (out / "JordanResumeAcmeSWE.pdf").write_bytes(b"%PDF")
    (out / "JordanResumeAcmeSWE.prev.pdf").write_bytes(b"%PDF")
    (out / "JordanCoverLetterAcmeSWE.md").write_text("Dear team,\nI build tools.\n")
    (out / "JordanCoverLetterAcmeSWE.tex").write_text(LETTER_TEMPLATE)
    (out / "JordanCoverLetterAcmeSWE.pdf").write_bytes(b"%PDF")
    (out / "jd.txt").write_text("Acme wants Python\n")
    (out / "memory.md").write_text("- Authorised to work here\n")
    return tmp_path


def bbox(bottom_frac, height=792):
    y = round(bottom_frac * height, 3)
    return (f'<doc><page width="612.000000" height="{height}.000000">\n'
            '<word xMin="1" yMin="10" xMax="50" yMax="100.000000">Hi</word>\n'
            f'<word xMin="1" yMin="10" xMax="50" yMax="{y}">Bye</word>\n</page></doc>')


def fake_runner(pages=1, bottom=0.93):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        tool = argv[0]
        if tool == "pdfinfo":
            out = f"Pages:          {pages}\n"
        elif tool == "pdfimages":
            out = PDFIMAGES_HEADER + "   1     0 image 600 120 rgb 3 8 image no 9 0 150 150 12K 5%\n"
        elif "-bbox" in argv:
            if bottom is None:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="boom")
            out = bbox(bottom)
        else:
            out = "Technical Skills\n   • Languages: Java\nEducation\n"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    run.calls = calls
    return run


def test_check_folder_with_fake_runner(tmp_path):
    repo = make_repo(tmp_path)
    run = fake_runner()
    res = check.check_folder(repo, "out/x", today=TODAY, run=run)
    assert res["ok"] is True, res
    names = sorted(f["file"] for f in res["files"])
    assert names == ["JordanCoverLetterAcmeSWE.pdf", "JordanResumeAcmeSWE.pdf"]
    kinds_ = {f["file"]: f["kind"] for f in res["files"]}
    assert kinds_["JordanResumeAcmeSWE.pdf"] == "resume"
    assert kinds_["JordanCoverLetterAcmeSWE.pdf"] == "cover"
    assert not any("prev" in str(a) for argv in run.calls for a in argv)


def _resume(res):
    return next(f for f in res["files"] if f["kind"] == "resume")


def test_text_bottom_reads_page_one():
    html = ('<doc><page width="612.0" height="792.0">'
            '<word xMin="1" yMin="1" xMax="2" yMax="100">a</word>'
            '<word xMin="1" yMin="1" xMax="2" yMax="700">b</word></page>'
            '<page width="612.0" height="792.0">'
            '<word xMin="1" yMin="1" xMax="2" yMax="780">c</word></page></doc>')
    assert check.text_bottom(html) == 700 / 792


def test_text_bottom_none_on_garbage():
    assert check.text_bottom("") is None
    assert check.text_bottom('<page width="612" height="792"></page>') is None
    assert check.text_bottom('<page width="612" height="tall"><word yMax="5">a</word></page>') is None


def test_check_folder_short_page_not_ok(tmp_path):
    res = check.check_folder(make_repo(tmp_path), "out/x", today=TODAY, run=fake_runner(bottom=0.60))
    assert _resume(res)["text_bottom"] == 0.6
    assert next(f for f in res["files"] if f["kind"] == "cover")["text_bottom"] is None
    assert res["min_text_bottom"] == check.MIN_TEXT_BOTTOM
    assert res["ok"] is False


def test_check_folder_full_page_ok(tmp_path):
    res = check.check_folder(make_repo(tmp_path), "out/x", today=TODAY, run=fake_runner(bottom=0.93))
    assert _resume(res)["text_bottom"] == 0.93
    assert res["ok"] is True, res


def test_check_folder_bbox_failure_is_none_not_error(tmp_path):
    res = check.check_folder(make_repo(tmp_path), "out/x", today=TODAY, run=fake_runner(bottom=None))
    assert _resume(res)["text_bottom"] is None
    assert "error" not in res
    assert res["ok"] is True, res


def test_check_folder_two_pages_not_ok(tmp_path):
    repo = make_repo(tmp_path)
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner(pages=2))
    assert res["ok"] is False
    assert all(f["pages"] == 2 for f in res["files"])


def _no_image_for(word):
    base = fake_runner()

    def run(argv, **kwargs):
        if argv[0] == "pdfimages" and word in argv[-1]:
            base.calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=PDFIMAGES_HEADER, stderr="")
        return base(argv, **kwargs)

    return run


def test_check_folder_cover_letter_needs_no_footer(tmp_path):
    # the letter template has no footer image; only the resume carries the footer
    repo = make_repo(tmp_path)
    res = check.check_folder(repo, "out/x", today=TODAY, run=_no_image_for("CoverLetter"))
    cover = next(f for f in res["files"] if f["kind"] == "cover")
    assert cover["footer"] is None
    assert res["ok"] is True, res


def test_check_folder_resume_without_footer_not_ok(tmp_path):
    repo = make_repo(tmp_path)
    res = check.check_folder(repo, "out/x", today=TODAY, run=_no_image_for("Resume"))
    resume = next(f for f in res["files"] if f["kind"] == "resume")
    assert resume["footer"] is False
    assert res["ok"] is False


def test_check_folder_missing_tool(tmp_path):
    repo = make_repo(tmp_path)

    def run(argv, **kwargs):
        raise FileNotFoundError(argv[0])

    res = check.check_folder(repo, "out/x", today=TODAY, run=run)
    assert res["ok"] is False
    assert "pdfinfo" in res["error"]
    assert all(f["pages"] is None for f in res["files"])


def test_check_folder_lints_letter_md_not_tex(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "out/x/JordanCoverLetterAcmeSWE.md").write_text("Dear team,\nI would leverage 55% more.\n")
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    cover = next(f for f in res["files"] if f["kind"] == "cover")
    assert {h["kind"] for h in cover["lint"]} == {"phrase", "number"}
    assert res["ok"] is False


def test_cli_missing_folder(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert check.main(["out/nope"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False
    assert data["error"]


def test_check_reads_out_folder_master_only(tmp_path):
    """No fallback to resume/master.tex: a stale copy there must not be used."""
    repo = make_repo(tmp_path)
    (repo / "out" / "x" / "master.tex").unlink()
    (repo / "resume").mkdir()
    (repo / "resume" / "master.tex").write_text(MASTER.replace("11pt", "10pt") + "12K+ contracts\n")
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    resume = next(f for f in res["files"] if f["kind"] == "resume")
    assert resume["layout"] == []
    assert [h["text"] for h in resume["lint"] if h["kind"] == "number"] == ["12K+"]


def test_read_tolerates_non_utf8_bytes(tmp_path):
    p = tmp_path / "jd.txt"
    p.write_bytes(b"caf\xe9 and 25% growth\n")
    text = check._read(p)
    assert "25% growth" in text


# ---- profile.json ----

def test_missing_profile_json_is_an_error(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "out/x/profile.json").unlink()
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    assert res == {"ok": False, "files": [], "error": "profile.json is missing from out/x"}


def test_unreadable_profile_json_is_an_error(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "out/x/profile.json").write_text("{not json")
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    assert res == {"ok": False, "files": [], "error": "profile.json is invalid in out/x"}


def _profile_with(repo, **changes):
    path = repo / "out/x/profile.json"
    data = json.loads(path.read_text())
    for k, v in changes.items():
        if v is KeyError:
            data.pop(k)
        else:
            data[k] = v
    path.write_text(json.dumps(data))


@pytest.mark.parametrize("changes", [
    {"short_name": ""}, {"short_name": "  "}, {"short_name": KeyError}, {"footer": KeyError},
    {"footer": "false"}, {"footer": "no"}, {"footer": 1}, {"footer": None}, {"short_name": 5},
])
def test_unusable_profile_json_is_invalid(tmp_path, changes):
    repo = make_repo(tmp_path)
    _profile_with(repo, **changes)
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    assert res == {"ok": False, "files": [], "error": "profile.json is invalid in out/x"}


def test_footer_expected_and_present_is_ok(tmp_path):
    repo = make_repo(tmp_path)
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    assert res["ok"] is True, res


def test_footer_expected_and_missing_is_not_ok(tmp_path):
    repo = make_repo(tmp_path)
    res = check.check_folder(repo, "out/x", today=TODAY, run=_no_image_for("Resume"))
    assert res["ok"] is False


def test_footer_not_expected_and_present_is_not_ok(tmp_path):
    repo = make_repo(tmp_path)
    write_profile(repo / "out/x", footer=False)
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    resume = next(f for f in res["files"] if f["kind"] == "resume")
    assert resume["footer"] is True
    assert resume["footer_expected"] is False
    assert res["ok"] is False


def test_footer_not_expected_and_absent_is_ok(tmp_path):
    repo = make_repo(tmp_path)
    write_profile(repo / "out/x", footer=False)
    res = check.check_folder(repo, "out/x", today=TODAY, run=_no_image_for("Resume"))
    resume = next(f for f in res["files"] if f["kind"] == "resume")
    assert resume["footer_expected"] is False
    assert res["ok"] is True, res


def test_cover_layout_is_compared_to_the_out_folders_template(tmp_path):
    repo = make_repo(tmp_path)
    # a template in prompts/ must not be used
    (repo / "prompts").mkdir()
    (repo / "prompts" / "letter-template.tex").write_text(LETTER_TEMPLATE.replace("1in", "2in"))
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    assert res["ok"] is True, res
    (repo / "out/x/letter-template.tex").write_text(LETTER_TEMPLATE.replace("1in", "2in"))
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    cover = next(f for f in res["files"] if f["kind"] == "cover")
    assert cover["layout"] and res["ok"] is False


def test_files_with_another_prefix_are_ignored(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "out/x/SamResumeAcmeSWE.pdf").write_bytes(b"%PDF")
    (repo / "out/x/SamCoverLetterAcmeSWE.pdf").write_bytes(b"%PDF")
    res = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    assert sorted(f["file"] for f in res["files"]) == [
        "JordanCoverLetterAcmeSWE.pdf", "JordanResumeAcmeSWE.pdf"]


@pytest.mark.parametrize("folder", ["../../home", "/data", "out/a/b", "out", "out/..", "out/"])
def test_check_folder_takes_only_out_name(tmp_path, folder):
    res = check.check_folder(make_repo(tmp_path), folder, today=TODAY, run=fake_runner())
    assert res == {"ok": False, "files": [], "error": "the folder must be out/<name>"}


def test_check_folder_accepts_a_trailing_slash(tmp_path):
    repo = make_repo(tmp_path)
    plain = check.check_folder(repo, "out/x", today=TODAY, run=fake_runner())
    assert check.check_folder(repo, "out/x/", today=TODAY, run=fake_runner()) == plain
