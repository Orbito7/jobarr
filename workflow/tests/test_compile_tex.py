"""Tests for scripts/compile_tex.py, with a fake `tectonic` on PATH. Run from the jobHunt
root: .venv/bin/pytest -q tests/test_compile_tex.py"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import compile_tex  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A stand-in repo with out/acme/A.tex, and a fake tectonic that logs its arguments."""
    r = tmp_path / "repo"
    (r / "out" / "acme").mkdir(parents=True)
    (r / "out" / "acme" / "A.tex").write_text("\\documentclass{article}", encoding="utf-8")
    (r / "prompts").mkdir()
    (r / "prompts" / "letter-template.tex").write_text("x", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "tectonic"
    fake.write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$FAKE_TECTONIC_LOG"\n'
                    'exit "${FAKE_TECTONIC_EXIT:-0}"\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_TECTONIC_LOG", str(tmp_path / "argv.log"))
    return r


def _logged(tmp_path):
    log = tmp_path / "argv.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else None


def test_compiles_with_fixed_flags(repo, tmp_path):
    assert compile_tex.main(["out/acme/A.tex"], repo=repo) == 0
    folder = repo / "out" / "acme"
    assert _logged(tmp_path) == ["--untrusted", "--outdir", str(folder), str(folder / "A.tex")]


def test_passes_tectonics_exit_code_through(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_TECTONIC_EXIT", "1")
    assert compile_tex.main(["out/acme/A.tex"], repo=repo) == 1
    assert _logged(tmp_path) is not None


@pytest.mark.parametrize("argv", [
    [],
    ["out/acme/A.tex", "out/acme/A.tex"],
    ["out/acme/A.tex", "--outdir", "/tmp"],
    ["-Zshell-escape"],
    ["--web-bundle=http://example.invalid/b"],
    ["-X"],
    [""],
    ["out/acme/A.pdf"],
    ["out/acme/missing.tex"],
    ["out/A.tex"],
    ["out/acme/sub/A.tex"],
    ["out/acme/../../prompts/letter-template.tex"],
    ["prompts/letter-template.tex"],
    ["../repo/out/acme/A.tex/../../../prompts/letter-template.tex"],
    ["/etc/hostname"],
])
def test_refuses_anything_but_one_tex_in_an_out_folder(repo, tmp_path, argv):
    assert compile_tex.main(argv, repo=repo) == 2
    assert _logged(tmp_path) is None  # tectonic was never run


def test_accepts_an_absolute_path_inside_out(repo, tmp_path):
    assert compile_tex.main([str(repo / "out" / "acme" / "A.tex")], repo=repo) == 0
    assert _logged(tmp_path)[-1] == str(repo / "out" / "acme" / "A.tex")


def test_refuses_a_folder_that_is_a_link_to_somewhere_else(repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "A.tex").write_text("x", encoding="utf-8")
    (repo / "out" / "evil").symlink_to(outside, target_is_directory=True)
    assert compile_tex.main(["out/evil/A.tex"], repo=repo) == 2
    assert _logged(tmp_path) is None


def test_missing_tectonic_is_reported(repo, tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert compile_tex.main(["out/acme/A.tex"], repo=repo) == 127


def test_runs_as_a_script_from_the_repo_root():
    p = subprocess.run([sys.executable, "scripts/compile_tex.py"], cwd=ROOT,
                       capture_output=True, text=True)
    assert p.returncode == 2 and "usage:" in p.stderr


@pytest.mark.parametrize("tex", [
    r"\input{/etc/hostname}", r"\input /etc/hostname", r"^^5cinput{/etc/hostname}",
    r"\include{x}", r"\openin1=/etc/hostname", r"\csname input\endcsname",
    r"\catcode`\~=0", r"\includegraphics{/data/footer.png}", r"\includegraphics[w=1]{../x/f.png}",
    r"\usepackage{../evil}", r"\documentclass{/tmp/x}", r"\scantokens{x}", r"\graphicspath{{/}}",
])
def test_reading_outside_the_folder_is_refused(tex):
    assert compile_tex.tex_problems(tex)


def test_the_shipped_tex_files_pass():
    for rel in ("resume/template.tex", "prompts/letter-template.tex", "../tests/fixtures/master.tex"):
        assert compile_tex.tex_problems((ROOT / rel).read_text(encoding="utf-8")) == []


def test_includegraphics_of_a_file_in_the_folder_passes():
    assert compile_tex.tex_problems(r"\includegraphics[width=\textwidth]{footer.png}") == []


def test_a_staged_out_folder_passes(tmp_path):
    for n in ("A.tex", "master.tex", "profile.json", "letter-template.tex", "footer.png", "image.png",
              "source-notes.md", "jd.txt", "memory.md", "change-request.md", "answers.json",
              "result.json", "report.md", "report.prev.md", "A.prev.pdf", "A.pdf"):
        (tmp_path / n).write_bytes(b"x")
    assert compile_tex.folder_problems(tmp_path) == []


@pytest.mark.parametrize("name", ["graphics.cfg", "evil.sty", "x.cls", "A.aux", "sub/x.def"])
def test_a_file_tex_could_load_is_refused(tmp_path, name):
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_text("x")
    assert compile_tex.folder_problems(tmp_path)


def test_refused_tex_never_reaches_tectonic(repo, tmp_path):
    (repo / "out" / "acme" / "A.tex").write_text(r"\input{/etc/hostname}", encoding="utf-8")
    assert compile_tex.main(["out/acme/A.tex"], repo) == 2
    assert _logged(tmp_path) is None


@pytest.mark.parametrize("tex", [
    r"\includegraphics*{/etc/x.png}", "\\usepackage%\n{/etc/x}", "\\includegraphics%\n{/etc/x.png}",
    r"\includegraphics{{/etc/x}}", r"\includegraphics[a=[b]]{/etc/x}", r"\includegraphics[a][b]{/etc/x}",
    r"\makeatletter@\@input{/etc/hostname}", r"\@input{/etc/hostname}", r"\@iinput{x}", r"\input@{x}",
    r"\pdfximage{/etc/x}", r"\special{pdf:epdf /etc/x}", r"\bibliography{/etc/x}",
    r"\inputminted{c}{/etc/x}", r"\string\in put{x}", r"\detokenize{\in}", r"\ExplSyntaxOn",
    r"\begin{filecontents*}{a.tex}x\end{filecontents*}", r"\addtocontents{toc}{x}",
    r"\include*{x}", r"\read16", r"\openin1", r"\input{glyphtounicode}\input{/etc/x}",
    "\\input{glyphtounicode}\r\n\\input{/etc/x}", r"\href{x}{~/notes}", "see ../x",
])
def test_review_bypasses_are_refused(tex):
    assert compile_tex.tex_problems(tex)


@pytest.mark.parametrize("tex", [
    r"\input{glyphtounicode} more text", "Python / Go", r"\href{https://github.com/x}{github.com/x}",
    r"\usepackage[usenames,dvipsnames]{color}", "\\usepackage[\n  hidelinks\n]{hyperref}",
    r"\includegraphics[width=0.5\textwidth]{footer.png}",
])
def test_ordinary_text_still_passes(tex):
    assert compile_tex.tex_problems(tex) == []


def test_a_sibling_glyphtounicode_is_refused(tmp_path):
    (tmp_path / "glyphtounicode.tex").write_text("x")
    assert compile_tex.folder_problems(tmp_path)


def test_a_sibling_tex_is_scanned_and_named(tmp_path):
    (tmp_path / "B.tex").write_text(r"\input{/etc/x}")
    assert any("B.tex" in p for p in compile_tex.folder_problems(tmp_path))


def test_symlinks_are_refused(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text("x")
    d = tmp_path / "d"
    d.mkdir()
    (tmp_path / "l.tex").symlink_to(real)
    (tmp_path / "ld").symlink_to(d)
    (tmp_path / "broken.sty").symlink_to(tmp_path / "nope")
    probs = " ".join(compile_tex.folder_problems(tmp_path))
    for n in ("l.tex", "ld", "broken.sty"):
        assert n in probs


# ---- fix wave: package allowlist, more banned names, environment names, line numbers ----

@pytest.mark.parametrize("tex", [
    r"\usepackage{catchfile}\def\a#1{#1}\CatchFileDef\x{\a/etc/hostname}{}\meaning\x",
    r"\usepackage{datatool}\def\a#1{#1}\DTLloaddb{d}{\a/proc/self/environ}",
    r"\usepackage{attachfile2}\def\a#1{#1}\textattachfile{\a/home/claude/.claude/.credentials.json}{x}",
    r"\usepackage{embedfile}\def\a#1{#1}\embedfile{\a/secrets/resume_backup}",
    r"\filedump length 4096 {\a/proc/self/environ}",
    r"\UseName{x}", r"\begin{\a x}", r"\begin{inp\a ut}", r"\end {x y}",
    r"\mdfivesum{x}", r"\filesize{x}", r"\filemoddate{x}", r"\pdffiledump{x}", r"\pdfmdfivesum{x}",
    r"\ExpandArgs{x}", r"\begin{input}", r"\begin{Includes}", r"\begin{filecontents*}",
])
def test_fix_wave_bypasses_are_refused(tex):
    assert compile_tex.tex_problems(tex)


@pytest.mark.parametrize("tex", [
    r"\begin{itemize}", r"\begin{tabular*}{\textwidth}{l}", r"\end{document}",
])
def test_ordinary_environments_pass(tex):
    assert compile_tex.tex_problems(tex) == []


def test_the_package_refusal_names_the_package_and_the_line():
    probs = compile_tex.tex_problems("a\nb\n\\usepackage{catchfile}\n")
    assert probs == ["line 3: package 'catchfile' is not allowed (only the packages your master "
                     "resume and the letter template use)"]


def test_every_problem_starts_with_a_line_number():
    probs = compile_tex.tex_problems("ok\n\\read16\n\\begin{inp\\a ut}\n\\usepackage{zzz}\n")
    assert probs and all(p.startswith("line ") for p in probs)
    assert any(p.startswith("line 2: ") for p in probs)


def test_the_shipped_files_use_no_package_outside_base_packages():
    for rel in ("resume/template.tex", "prompts/letter-template.tex", "../tests/fixtures/master.tex"):
        names = compile_tex.packages_in((ROOT / rel).read_text(encoding="utf-8"))
        assert names and names <= compile_tex.BASE_PACKAGES, (rel, names - compile_tex.BASE_PACKAGES)


def test_packages_in_reads_lists_and_options():
    assert compile_tex.packages_in("\\usepackage[a=b]{x, y}\\RequirePackage{z}\\documentclass{c}") \
        == {"x", "y", "z", "c"}


def test_the_folders_own_master_decides_the_extra_packages(tmp_path):
    (tmp_path / "A.tex").write_text(r"\usepackage{fontawesome5}", encoding="utf-8")
    (tmp_path / "master.tex").write_text(r"\documentclass{article}", encoding="utf-8")
    assert any("fontawesome5" in p for p in compile_tex.folder_problems(tmp_path))
    (tmp_path / "master.tex").write_text(r"\usepackage{fontawesome5}", encoding="utf-8")
    assert compile_tex.folder_problems(tmp_path) == []
    (tmp_path / "master.tex").unlink()
    (tmp_path / "letter-template.tex").write_text(r"\usepackage{fontawesome5}", encoding="utf-8")
    assert compile_tex.folder_problems(tmp_path) == []


def test_main_uses_the_folders_package_set(repo, tmp_path):
    folder = repo / "out" / "acme"
    (folder / "A.tex").write_text(r"\usepackage{fontawesome5}", encoding="utf-8")
    assert compile_tex.main(["out/acme/A.tex"], repo=repo) == 2
    (folder / "master.tex").write_text(r"\usepackage{fontawesome5}", encoding="utf-8")
    assert compile_tex.main(["out/acme/A.tex"], repo=repo) == 0


def test_folder_problems_keep_the_path_then_the_line(tmp_path):
    (tmp_path / "B.tex").write_text("x\n\n\n\\input{/etc/x}\n")
    assert any(p.startswith("B.tex: line 4: ") for p in compile_tex.folder_problems(tmp_path))


# ---- allowlist round: a command allowlist ----

FIXTURE_MASTER = ROOT.parent / "tests" / "fixtures" / "master.tex"

ALLOWLIST_BYPASSES = [
    r"\documentclass{article}\begin{document}\let\b\begin{x}\b{input}/home/claude/.claude/.credentials.json \endgroup\end{document}",
    r"\documentclass{article}\let\u\usepackage{ }\u{catchfile}\def\a#1{#1}\CatchFileDef\x{\a/etc/hostname}{}",
    r"\ProvidesExplFile{x}{2020/01/01}{1}{x}\use:c{input}/etc/hostname ",
    r"\ProvidesExplFile{x}{2020/01/01}{1}{x}\def\a#1{#1}\file_get:nnN{\a/etc/hostname}{}\l_tmpa_tl",
    r"\let\g\includegraphics{ }\def\a#1{#1}\g{\a/data/x.pdf}",
    r"\futurelet\a\b", r"\NewCommandCopy\a\begin", r"\RenewCommandCopy\a\b", r"\DeclareCommandCopy\a\b",
    r"\ProvidesExplPackage{x}{y}{z}{w}", r"\ProvidesExplClass{x}{y}{z}{w}",
    r"\usepackage{ }", r"\includegraphics{ }",
]


@pytest.mark.parametrize("tex", ALLOWLIST_BYPASSES)
def test_allowlist_round_inputs_are_refused(tex):
    assert compile_tex.tex_problems(tex)


def test_an_unknown_command_is_refused_with_its_line_once():
    probs = compile_tex.tex_problems("a\n\\foo \\foo\n\\foo\n")
    assert probs == ["line 2: \\foo is not allowed (a tailored file uses only the commands your master "
                     "resume, the letter template and common formatting use)"]


def test_banned_stays_refused_even_when_allowed():
    assert compile_tex.tex_problems(r"\let", None, frozenset({"let"}))
    assert compile_tex.tex_problems(r"\csname", None, frozenset({"csname"}))


def test_the_shipped_files_use_only_base_commands_or_banned():
    for rel in ("resume/template.tex", "prompts/letter-template.tex", "../tests/fixtures/master.tex"):
        names = compile_tex.commands_in((ROOT / rel).read_text(encoding="utf-8"))
        assert names - compile_tex.BASE_COMMANDS - set(compile_tex.BANNED) <= {"input"}, rel


def test_commands_in_reads_control_words_only():
    assert compile_tex.commands_in(r"\textbf{x}\\ \& \@input") == {"textbf"}


def test_a_command_the_masters_define_is_allowed_others_are_not(tmp_path):
    shutil_copy = (tmp_path / "master.tex")
    shutil_copy.write_text(FIXTURE_MASTER.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "A.tex").write_text(r"\resumeSubheading{a}{b}{c}{d}", encoding="utf-8")
    assert compile_tex.folder_problems(tmp_path) == []
    (tmp_path / "A.tex").write_text(r"\newcommand{\x}{y}\x", encoding="utf-8")
    assert any("\\x is not allowed" in p for p in compile_tex.folder_problems(tmp_path))


def test_let_and_def_follow_the_folders_master(tmp_path):
    (tmp_path / "master.tex").write_text(r"\documentclass{article}", encoding="utf-8")
    (tmp_path / "A.tex").write_text(r"\let\x\relax \def\y{z}", encoding="utf-8")
    probs = " ".join(compile_tex.folder_problems(tmp_path))
    assert "\\let is not allowed" in probs and "\\def is not allowed" in probs
    (tmp_path / "master.tex").write_text(r"\def\q{z}", encoding="utf-8")
    (tmp_path / "A.tex").write_text(r"\def\q{w}", encoding="utf-8")
    assert compile_tex.folder_problems(tmp_path) == []


def test_the_fixture_master_passes_in_its_own_folder(tmp_path):
    (tmp_path / "master.tex").write_text(FIXTURE_MASTER.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "A.tex").write_text(FIXTURE_MASTER.read_text(encoding="utf-8"), encoding="utf-8")
    assert compile_tex.folder_problems(tmp_path) == []
