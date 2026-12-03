"""resume_diff: the plain-words change list, the LaTeX diff and page probes."""

from __future__ import annotations

from pathlib import Path

from jobarr import resume_diff as rd
from jobarr import resume_tex as rt

FIXTURE = Path(__file__).parent / "fixtures" / "master.tex"
BODY = rt.split(FIXTURE.read_text(encoding="utf-8"))[1]
BUZZ_LAST = "\\item Entered crew notes into the county road condition log"
NEW = "\\item Set out traffic control for two culvert replacements on county roads."


def with_line_after(anchor: str, line: str, body: str = BODY) -> str:
    i = body.index(anchor)
    j = body.index("\n", i) + 1
    return body[:j] + line + "\n" + body[j:]


def test_add_bullet_to_entry():
    ch = rd.changes(BODY, with_line_after(BUZZ_LAST, NEW))
    assert len(ch) == 1
    c = ch[0]
    assert c["section"] == "Engineering Experience"
    assert c["entry"].startswith("Fairhaven County Roads Department")
    assert c["entry"].endswith("· Survey Assistant")
    assert c["added"] == ["Set out traffic control for two culvert replacements on county roads."]
    assert c["removed"] == [] and c["moved"] is False


def test_edit_skills_line():
    old = "\\item \\textbf{Analysis:} Python (pandas), Excel, MATLAB"
    new_body = BODY.replace(old, old + ", R")
    ch = rd.changes(BODY, new_body)
    assert len(ch) == 1
    assert ch[0]["section"] == "Skills" and ch[0]["entry"] is None
    assert ch[0]["added"] == ["Analysis: Python (pandas), Excel, MATLAB, R"]
    assert ch[0]["removed"] == ["Analysis: Python (pandas), Excel, MATLAB"]


ENTRY = """
\\resumeSubheading
{Brightwater Utilities}{Fairhaven, EX}
{Water Resources Intern}{2027}

\\vspace{2pt}
\\begin{itemize}
% --- Field work
\\item Read the reservoir gauges.
\\item Checked a pump curve.
\\end{itemize}
"""


def test_new_entry_and_removed_entry():
    anchor = "\\section{Course Projects}\n\\resumeSubHeadingList\n"
    added = BODY.replace(anchor, anchor + ENTRY)
    ch = rd.changes(BODY, added)
    assert len(ch) == 1
    assert ch[0]["entry"] == "Brightwater Utilities · Water Resources Intern"
    assert ch[0]["section"] == "Course Projects"
    assert ch[0]["added"] == ["Read the reservoir gauges.", "Checked a pump curve."]
    back = rd.changes(added, BODY)
    assert back[0]["removed"] == ["Read the reservoir gauges.", "Checked a pump curve."] and back[0]["added"] == []


def test_reorder_is_moved():
    a = "\\item Logged soil boring samples on three building sites and filed the field reports the same day."
    b = "\\item Checked concrete deliveries against the mix design and recorded the slump test results."
    swapped = BODY.replace(a, "@@A@@").replace(b, a).replace("@@A@@", b)
    ch = rd.changes(BODY, swapped)
    assert len(ch) == 1
    assert ch[0]["moved"] is True and ch[0]["added"] == [] and ch[0]["removed"] == []
    assert ch[0]["entry"] == "Ridgeline Civil Consultants · Engineering Intern"


def test_changes_ignore_whitespace_only_edits():
    messy = "\n".join(("\t" + ln + "   ") if ln.strip() else ln for ln in BODY.split("\n"))
    assert rd.changes(BODY, messy) == []
    assert rd.changes(BODY, BODY) == []


def test_changes_ignore_comment_edits():
    assert rd.changes(BODY, BODY.replace("% --- Field survey", "% --- Survey crew")) == []


def test_latex_diff_headers():
    d = rd.latex_diff(BODY, with_line_after(BUZZ_LAST, NEW))
    assert d.startswith("--- live\n+++ draft\n")
    assert "+" + NEW in d


def test_probes():
    ch = rd.changes(BODY, with_line_after(BUZZ_LAST, NEW))
    assert rd.probes(ch) == ["Set out traffic control for two"]
    removed = [{"section": "S", "entry": "Ridgeline Civil Consultants · Engineering Intern", "added": [],
                "removed": ["x"], "moved": False}]
    assert rd.probes(removed) == ["Ridgeline Civil Consultants"]
    assert rd.probes([{"section": "Education", "entry": None, "added": [], "removed": ["x"],
                       "moved": False}]) == ["Education"]
