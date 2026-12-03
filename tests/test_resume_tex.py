"""resume_tex: normalise, split/splice, the locked-mode allowlist and the role-comment rule."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobarr import profile
from jobarr import resume_tex as rt
from tests.resume_fakes import JORDAN, SAMPLE_FOOTER_ALIAS, sample_marked, sample_unmarked

FIXTURE = Path(__file__).parent / "fixtures" / "master.tex"
PASTE = ("Paste only the part from the first \\section on. The preamble and header are locked; "
         "Unlock layout to change them.")


def master() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_normalize_crlf_and_body_roundtrip():
    assert rt.normalize("a\r\nb\rc") == "a\nb\nc"
    m = master()
    body = rt.split(m)[1]
    assert rt.splice(m, body.replace("\n", "\r\n")) == m


def test_sha_ignores_line_endings():
    assert rt.sha("a\r\nb") == rt.sha("a\nb")
    assert len(rt.sha("x")) == 64


def test_split_boundaries():
    prefix, body, suffix = rt.split(master())
    assert body.startswith("\\section{Education}")
    assert "\\begin{document}" in prefix and "Morgan Reyes" in prefix
    assert suffix.startswith("\\end{document}")


def test_split_errors():
    with pytest.raises(rt.TexError):
        rt.split("\\begin{document}\nhi\n\\end{document}\n")
    with pytest.raises(rt.TexError):
        rt.split("\\begin{document}\n\\section{A}\nhi\n")


def test_splice_adds_trailing_newline():
    m = master()
    body = rt.split(m)[1].rstrip("\n")
    assert rt.splice(m, body).endswith("\\end{itemize}\n\\end{document}")


def test_live_master_passes_gate():
    body = rt.split(master())[1]
    assert rt.scan_allowlist(body) == []
    assert rt.role_comment_problems(body) == []


@pytest.mark.parametrize("snippet,name", [
    ("\\input{/etc/passwd}", "\\input"),
    ("\\fontsize{9}{10}", "\\fontsize"),
    ("\\setlength{\\x}{1pt}", "\\setlength"),
    ("\\linespread{2}", "\\linespread"),
    ("\\scantokens{x}", "\\scantokens"),
    ("\\special{x}", "\\special"),
    ("\\InputIfFileExists{a}{}{}", "\\InputIfFileExists"),
    ("\\@@input x", "\\@"),
    ("\\begin{input}x\\end{input}", "input"),
    ("^^5cinput{x}", "^^"),
    ("\\ExplSyntaxOn", "\\ExplSyntaxOn"),
    ("\\catcode`\\@=11", "\\catcode"),
    ("\\def\\x{}", "\\def"),
])
def test_allowlist_rejects(snippet, name):
    problems = rt.scan_allowlist("\\item ok " + snippet + "\n")
    assert problems, snippet
    assert any(name in p for p in problems), problems


def test_allowlist_message_copy():
    assert rt.scan_allowlist(r"\item \fontsize{9}{10}") == [
        "`\\fontsize` isn't allowed in a normal edit. Layout changes need Unlock layout."]


def test_allowlist_reports_each_bad_token_once():
    assert len(rt.scan_allowlist(r"\input{a} \input{b}")) == 1


def test_allowlist_comments():
    assert rt.scan_allowlist("% \\input{x}\n\\item ok\n") == []
    assert rt.scan_allowlist("\\item 50\\% \\input{x}\n")
    assert rt.scan_allowlist("% ^^5c\n")


def test_allowlist_environments():
    probs = rt.scan_allowlist("\\begin{tabular}{l}x\\end{tabular}\n")
    assert probs and "tabular" in probs[0]
    assert rt.scan_allowlist("\\begin{itemize}\n\\item a $|$ b\n\\end{itemize}\n") == []


def test_locked_body_with_preamble_gets_paste_message():
    assert rt.scan_allowlist(master()) == [PASTE]
    assert rt.scan_allowlist("\\documentclass{article}\n\\item x\n") == [PASTE]


ENTRY = """\\section{Technical Experience}
\\resumeSubHeadingList
\\resumeSubheading
{Acme Corp}{Here}
{Dev}{2026}
\\begin{itemize}
%s
\\end{itemize}
\\resumeSubHeadingListEnd
"""


def test_role_comments_untagged_bullet():
    probs = rt.role_comment_problems(ENTRY % "\\item no tag")
    assert probs == ["Bullet with no role comment under Acme Corp"]


def test_role_comments_tagged_ok():
    assert rt.role_comment_problems(ENTRY % "% --- Backend (x)\n\\item a\n\\item b") == []
    assert rt.role_comment_problems(ENTRY % "  % --- Ops\n  \\item a") == []


def test_role_comments_skills_exempt():
    body = "\\section{Technical Skills}\n\\begin{itemize}\n\\item \\textbf{Lang:} Java\n\\end{itemize}\n"
    assert rt.role_comment_problems(body) == []


def test_role_comments_new_itemize_resets():
    body = (ENTRY % "% --- A\n\\item a") + (ENTRY % "\\item untagged").replace(
        "\\section{Technical Experience}\n", "")
    assert len(rt.role_comment_problems(body)) == 1


def test_role_comments_section_resets_entry():
    body = (ENTRY % "% --- A\n\\item a") + (
        "\\section{Technical Skills}\n\\begin{itemize}\n\\item skills\n\\end{itemize}\n")
    assert rt.role_comment_problems(body) == []


def test_size_problem():
    assert rt.size_problem("a" * 1_000_001)
    assert rt.size_problem("a" * 1_000_000) is None


def test_plain():
    assert rt.plain(r"\textbf{Cloud \& Infra:} 99\%+ \${25k} 4--6") == "Cloud & Infra: 99%+ $25k 4–6"
    assert rt.plain(r"{Brightwater Utilities $|$ \href{https://x}{Site Plan}}") == "Brightwater Utilities | Site Plan"


# ---- review fix: hyperref reads % (and #, ~) in an \href URL as plain characters

def test_percent_in_href_url_is_not_a_comment():
    body = ("% --- Backend\n"
            "\\item Built \\href{https://a.dev/%}{\\input{/etc/hostname}\\catcode} things\n")
    probs = rt.scan_allowlist(body)
    assert probs, "the % inside the URL must not hide the rest of the line"


def test_href_url_charset():
    assert rt.scan_allowlist("\\item \\href{https://example.com/a_b?x=1&y=2}{Site Plan}\n") == []
    for url in ("https://a/%20", "https://a/#x", "https://a/~u", "https://a/\\x", "https://a/^^5c"):
        probs = rt.scan_allowlist(f"\\item \\href{{{url}}}{{x}}\n")
        assert probs, url


def test_href_url_cannot_span_a_comment_line():
    body = "\\item \\href{https://a/\n% x}{\\input{/etc/hostname}}\n"
    assert rt.scan_allowlist(body)


def test_trailing_comment_rejected():
    probs = rt.scan_allowlist("\\item 50 percent % note \\input{x}\n")
    assert probs == ["A % comment must be on its own line. Write \\% for a percent sign."]
    assert rt.scan_allowlist("  % --- Ops (roles)\n\\item 99\\%+ uptime\n") == []


def test_unicode_line_separators_become_newlines():
    for sep in (" ", " ", "\u0085", "\x0b", "\x0c"):
        assert rt.normalize(f"% c{sep}\\input{{x}}") == "% c\n\\input{x}"
        assert rt.scan_allowlist(f"% comment{sep}\\input{{x}}\n"), repr(sep)


HEADER = profile.render_header(JORDAN) + "\n"


def test_mark_blocks_wraps_header_and_footer():
    src = sample_unmarked()
    out = rt.mark_blocks(src)
    assert rt.has_blocks(out) and rt.FOOTER_LINE in out and SAMPLE_FOOTER_ALIAS not in out
    stripped = "".join(ln + "\n" for ln in out.split("\n")
                       if ln not in (rt.HEADER_BEGIN, rt.HEADER_END, rt.FOOTER_BEGIN, rt.FOOTER_END))
    assert stripped.rstrip("\n") == src.replace(SAMPLE_FOOTER_ALIAS, rt.FOOTER_FILE).rstrip("\n")
    lines = out.split("\n")
    assert lines[lines.index(rt.HEADER_BEGIN) + 1] == "\\begin{center}"
    assert lines[lines.index(rt.HEADER_END) - 1] == "\\end{center}"


def test_mark_blocks_is_idempotent():
    once = rt.mark_blocks(sample_unmarked())
    assert rt.mark_blocks(once) == once


def test_mark_blocks_says_what_is_missing():
    src = sample_unmarked()
    with pytest.raises(rt.TexError, match="header"):
        rt.mark_blocks(src.replace("\\begin{center}", "").replace("\\end{center}", ""))
    with pytest.raises(rt.TexError, match="footer"):
        rt.mark_blocks(src.replace("\\fancyfoot", "\\other"))


def test_mark_blocks_ignores_a_center_block_below_the_first_section():
    src = sample_unmarked().replace("\\begin{center}\n  {\\LARGE \\textbf{Old Name}} \\\\\n  \\small old@example.com\n\\end{center}\n", "")
    src = src.replace("Python, TeX", "\\begin{center}x\\end{center}")
    with pytest.raises(rt.TexError, match="header"):
        rt.mark_blocks(src)


def test_has_blocks_needs_every_marker_once_alone_on_its_line():
    m = sample_marked()
    assert rt.has_blocks(m)
    assert not rt.has_blocks(sample_unmarked())
    assert not rt.has_blocks(m.replace(rt.HEADER_END + "\n", ""))
    assert not rt.has_blocks(m + rt.HEADER_END + "\n")
    assert not rt.has_blocks(m.replace(rt.FOOTER_END, rt.FOOTER_END + " x"))


def test_fill_header_and_footer_on():
    out = rt.fill(sample_marked(), HEADER, True)
    assert HEADER in out and rt.FOOTER_LINE in out and "Old Name" not in out


def test_fill_replaces_the_old_header():
    other = HEADER.replace("Jordan Avery", "Pat Example")
    out = rt.fill(sample_marked(), other, True)
    assert "Pat Example" in out and "Jordan Avery" not in out and rt.has_blocks(out)


def test_fill_footer_off_removes_only_the_footer_line():
    out = rt.fill(sample_marked(), HEADER, False)
    assert rt.FOOTER_LINE not in out and "\\addtolength{\\textheight}{1.0in}" in out
    assert rt.has_blocks(out) and HEADER in out and "\\section{Technical Skills}" in out
    assert rt.fill(out, HEADER, True) == rt.fill(sample_marked(), HEADER, True)


def test_fill_twice_is_stable():
    once = rt.fill(sample_marked(), HEADER, True)
    assert rt.fill(once, HEADER, True) == once


def test_fill_leaves_an_unmarked_file_alone():
    src = sample_unmarked()
    assert rt.fill(src, HEADER, False) == rt.normalize(src)


def test_split_still_puts_the_header_in_the_prefix():
    prefix, body, suffix = rt.split(rt.fill(sample_marked(), HEADER, True))
    assert HEADER in prefix and rt.HEADER_END in prefix and rt.FOOTER_LINE in prefix
    assert body.startswith("\\section{Technical Skills}") and suffix.startswith("\\end{document}")


def test_mark_blocks_leaves_the_marked_fixture_unchanged():
    out = rt.mark_blocks(master())
    assert rt.has_blocks(out) and rt.FOOTER_LINE in out and SAMPLE_FOOTER_ALIAS not in out
    assert rt.mark_blocks(out) == out


def test_mark_blocks_refuses_two_footer_lines():
    src = sample_unmarked()
    line = [ln for ln in src.split("\n") if "fancyfoot" in ln][0]
    with pytest.raises(rt.TexError, match="2 footer lines"):
        rt.mark_blocks(src.replace(line, line + "\n" + line))


def test_mark_blocks_refuses_partial_or_duplicated_markers():
    m = sample_marked()
    with pytest.raises(rt.TexError, match="jobhub:header:end"):
        rt.mark_blocks(sample_unmarked().replace("\\section{Technical Skills}",
                                                 rt.HEADER_END + "\n\\section{Technical Skills}"))
    with pytest.raises(rt.TexError, match="marker"):
        rt.mark_blocks(m + rt.FOOTER_BEGIN + "\n")
    with pytest.raises(rt.TexError, match="marker"):
        rt.mark_blocks(m.replace(rt.FOOTER_END + "\n", ""))


def test_mark_blocks_takes_the_first_center_block_as_the_header():
    src = sample_unmarked().replace("\\section{Technical Skills}",
                                    "\\begin{center}\nsecond\n\\end{center}\n\\section{Technical Skills}")
    out = rt.mark_blocks(src)
    lines = out.split("\n")
    assert "Old Name" in "\n".join(lines[lines.index(rt.HEADER_BEGIN):lines.index(rt.HEADER_END)])
    assert "second" not in "\n".join(lines[lines.index(rt.HEADER_BEGIN):lines.index(rt.HEADER_END)])


def test_mark_blocks_fancyfoot_without_image_is_missing_footer():
    src = sample_unmarked().replace(f"\\includegraphics[height=0.9cm]{{{SAMPLE_FOOTER_ALIAS}}}", "x")
    with pytest.raises(rt.TexError, match="footer"):
        rt.mark_blocks(src)


def test_crlf_input_for_mark_has_and_fill():
    crlf = sample_unmarked().replace("\n", "\r\n")
    assert rt.mark_blocks(crlf) == rt.mark_blocks(sample_unmarked())
    marked = sample_marked()
    assert rt.has_blocks(marked.replace("\n", "\r\n"))
    assert rt.mark_blocks(marked.replace("\n", "\r\n")) == marked
    assert rt.fill(marked.replace("\n", "\r\n"), HEADER, True) == rt.fill(marked, HEADER, True)


def test_fill_leaves_every_line_outside_the_blocks_identical():
    m = sample_marked().split("\n")

    def outside(lines):
        out, skip = [], False
        for ln in lines:
            if ln in (rt.HEADER_BEGIN, rt.FOOTER_BEGIN):
                skip = True
                out.append(ln)
            elif ln in (rt.HEADER_END, rt.FOOTER_END):
                skip = False
                out.append(ln)
            elif not skip:
                out.append(ln)
        return out

    other = HEADER.replace("Jordan Avery", "Pat Example")
    for footer in (True, False):
        assert outside(rt.fill(sample_marked(), other, footer).split("\n")) == outside(m)


TEMPLATE_PATH = Path(__file__).parent.parent / "workflow" / "resume" / "template.tex"


def test_template_passes_the_text_rules():
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    body = rt.split(template)[1]
    assert rt.scan_allowlist(body) == [] and rt.role_comment_problems(body) == []
    assert rt.has_blocks(template)
    assert "Your Name" in template and "Example Company" in template


def test_template_preamble_matches_the_fixture():
    def pre(t):
        return t[:t.index("\\begin{document}")]
    assert pre(TEMPLATE_PATH.read_text(encoding="utf-8")) == pre(master())
