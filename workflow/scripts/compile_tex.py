#!/usr/bin/env python3
"""Compile one tailored .tex with tectonic, always with the same flags.

Usage (from the repo root): python3 scripts/compile_tex.py out/<folder>/<name>.tex

This is the only way a headless run compiles. Jobarr's worker allows this script and does not
allow `tectonic` itself, because tectonic's options can write outside the out folder
(--outdir, --makefile-rules), fetch from any URL (--web-bundle), load other bundles and
formats (--bundle, --format) and switch on unstable features (-Z, -X). So this takes exactly
one argument, a .tex file directly inside a folder under out/, and runs

    tectonic --untrusted --outdir <that folder> <that file>

The PDF lands next to the .tex. Exits with tectonic's exit code; 2 for a bad argument,
127 when tectonic isn't installed, 124 when it takes too long. Never edits a file itself.
Stdlib only.

Untrusted mode still reads absolute paths, so before it starts tectonic this refuses (exit 2,
`compile_tex: refused: <problem>`) a .tex that could read outside its folder (tex_problems) and a
folder that holds a file TeX could load by name, such as x.sty (folder_problems).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TIMEOUT_S = 180
USAGE = "usage: python3 scripts/compile_tex.py out/<folder>/<name>.tex"


ALLOWED_SUFFIXES = frozenset({".tex", ".pdf", ".png", ".jpg", ".jpeg", ".json", ".md", ".txt"})

BANNED = ("include", "InputIfFileExists", "@@input", "openin", "read", "readline", "openout",
          "catcode", "csname", "begincsname", "scantokens", "makeatletter", "graphicspath",
          "lstinputlisting", "verbatiminput", "VerbatimInput", "includepdf", "XeTeXpdffile",
          "XeTeXpicfile", "string", "detokenize", "ExplSyntaxOn", "import", "subfile",
          "bibliography", "addbibresource", "special", "pdfximage", "addtocontents",
          "addcontentsline", "tableofcontents", "filedump", "mdfivesum", "filesize", "filemoddate",
          "pdffiledump", "pdfmdfivesum", "UseName", "ExpandArgs", "let", "futurelet",
          "NewCommandCopy", "RenewCommandCopy", "DeclareCommandCopy", "ProvidesExplPackage",
          "ProvidesExplClass", "ProvidesExplFile")
# Every package and class the three shipped files (resume/template.tex, prompts/letter-template.tex,
# tests/fixtures/master.tex) load. A run may also load what the folder's own master.tex and
# letter-template.tex load; the agent cannot edit those two.
BASE_PACKAGES = frozenset({"article", "fullpage", "babel", "hyperref", "geometry", "color", "enumitem",
                           "fancyhdr", "graphicx", "helvet", "iftex", "latexsym", "lmodern", "parskip",
                           "tabularx", "titlesec"})
# Every control word the three shipped files use, plus common formatting commands. A tailored
# file may use these and the control words of the folder's own master.tex and letter-template.tex
# (see allowed_commands). BANNED stays refused whatever the allowed set holds.
BASE_COMMANDS = frozenset({
    "Huge", "LARGE", "LaTeX", "Large", "TeX", "addtolength", "baselineskip", "begin",
    "bfseries", "bigskip", "cdot", "centering", "clearpage", "cline", "color", "colorbox",
    "columnwidth", "documentclass", "dots", "emph", "end", "enspace", "evensidemargin",
    "extracolsep", "familydefault", "fancyfoot", "fancyhf", "fbox", "fi", "fill", "fontsize",
    "footnotesize", "footrulewidth", "headrulewidth", "hfill", "hline", "hphantom", "href",
    "hrule", "hskip", "hspace", "huge", "ifPDFTeX", "includegraphics", "indent", "item",
    "itshape", "kern", "large", "ldots", "linebreak", "linespread", "linewidth", "makebox",
    "mbox", "mdseries", "medskip", "multicolumn", "newcommand", "newline", "newpage",
    "noindent", "nolinebreak", "nopagebreak", "normalsize", "oddsidemargin", "pagebreak",
    "pagestyle", "par", "parbox", "parindent", "parskip", "pdfgentounicode", "phantom",
    "qquad", "quad", "raggedbottom", "raggedleft", "raggedright", "raisebox", "renewcommand",
    "resizebox", "resumeSubHeadingList", "resumeSubHeadingListEnd", "resumeSubheading",
    "rmfamily", "rule", "scalebox", "scriptsize", "scshape", "section", "selectfont",
    "setlength", "setlist", "sfdefault", "sffamily", "small", "smallskip", "strut",
    "tabcolsep", "tabularnewline", "textasciitilde", "textbackslash", "textbar", "textbf",
    "textbullet", "textcolor", "textemdash", "textendash", "textheight", "textit", "textmd",
    "textnormal", "textperiodcentered", "textrm", "textsc", "textsf", "textsubscript",
    "textsuperscript", "texttt", "textup", "textwidth", "thinspace", "times", "tiny",
    "titleformat", "titlerule", "titlespacing", "today", "topmargin", "ttfamily", "underline",
    "upshape", "url", "urlstyle", "usepackage", "vfill", "vphantom", "vskip", "vspace"
})
_COMMAND_HINT = ("a tailored file uses only the commands your master resume, the letter template "
                 "and common formatting use")
_WORD_RE = re.compile(r"\\([A-Za-z]+)")
_PACKAGE_COMMANDS = ("usepackage", "RequirePackage", "documentclass", "LoadClass")
_PACKAGE_HINT = "only the packages your master resume and the letter template use"
_FILE_COMMANDS = ("includegraphics", "usepackage", "RequirePackage", "documentclass", "LoadClass")
_ALLOWED_INPUT = r"\input{glyphtounicode}"
_BANNED_RE = re.compile(r"\\(" + "|".join(re.escape(b) for b in BANNED) + r")(?![A-Za-z])")
_CONTROL_WORD_RE = re.compile(r"\\([A-Za-z@]+)")
_FILE_CMD_RE = re.compile(r"\\(" + "|".join(_FILE_COMMANDS) + r")(?![A-Za-z])")
_FILE_ARG_RE = re.compile(r"\s*(\[[^\[\]{}%]*\])?\s*\{([A-Za-z0-9_.,\-\s]+)\}")
_ABSOLUTE_RE = re.compile(r"[{\[=,]\s*/")
_PACKAGE_CMD_RE = re.compile(r"\\(" + "|".join(_PACKAGE_COMMANDS) + r")(?![A-Za-z])")
_ENV_CMD_RE = re.compile(r"\\(begin|end)(?![A-Za-z])")
_ENV_OK_RE = re.compile(r"\\(?:begin|end)\s*\{([A-Za-z*]+)\}")
_ENV_BAD_PARTS = ("input", "include", "filecontents")


def packages_in(text: str) -> set[str]:
    """The package and class names this text loads."""
    names: set[str] = set()
    for m in _PACKAGE_CMD_RE.finditer(text):
        arg = _FILE_ARG_RE.match(text, m.end())
        if arg:
            names.update(n.strip() for n in arg.group(2).split(",") if n.strip())
    return names


def commands_in(text: str) -> set[str]:
    """The control words (a backslash and letters) in this text."""
    return set(_WORD_RE.findall(text))


def allowed_commands(folder: Path) -> frozenset[str]:
    """BASE_COMMANDS plus the control words of the folder's master.tex and letter-template.tex."""
    names = set(BASE_COMMANDS)
    for name in ("master.tex", "letter-template.tex"):
        f = Path(folder) / name
        if f.is_file() and not f.is_symlink():
            names |= commands_in(f.read_text(encoding="utf-8", errors="replace"))
    return frozenset(names)


def allowed_packages(folder: Path) -> frozenset[str]:
    """BASE_PACKAGES plus what the folder's master.tex and letter-template.tex load."""
    names = set(BASE_PACKAGES)
    for name in ("master.tex", "letter-template.tex"):
        f = Path(folder) / name
        if f.is_file() and not f.is_symlink():
            names |= packages_in(f.read_text(encoding="utf-8", errors="replace"))
    return frozenset(names)


def tex_problems(text: str, allowed_packages: frozenset[str] | None = None,
                 allowed_commands: frozenset[str] | None = None) -> list[str]:
    """One plain line per reason this .tex could read a file outside its folder, each starting
    `line N: `. allowed_packages=None means BASE_PACKAGES."""
    allowed = BASE_PACKAGES if allowed_packages is None else allowed_packages
    commands = BASE_COMMANDS if allowed_commands is None else allowed_commands
    problems: list[str] = []
    original = text

    def add(pos: int, msg: str) -> None:
        line = f"line {original.count(chr(10), 0, pos) + 1}: {msg}"
        if line not in problems:
            problems.append(line)

    for m in re.finditer(r"\^\^", text):
        add(m.start(), "^^ is not allowed (TeX turns ^^5c into a backslash)")
    text = text.replace(_ALLOWED_INPUT, " " * len(_ALLOWED_INPUT))  # same length: lines keep their numbers
    for m in _CONTROL_WORD_RE.finditer(text):
        name = m.group(1)
        low = name.lower()
        if "input" in low:
            add(m.start(), r"\input is only allowed as \input{glyphtounicode}")
        elif "include" in low and name != "includegraphics":
            add(m.start(), f"\\{name} is not allowed")
    for m in _BANNED_RE.finditer(text):
        add(m.start(), f"\\{m.group(1)} is not allowed")
    seen: set[str] = set()
    for m in _WORD_RE.finditer(text):
        name = m.group(1)
        low = name.lower()
        if name in seen or name in BANNED or name in commands or "input" in low or "include" in low:
            continue
        seen.add(name)
        add(m.start(), f"\\{name} is not allowed ({_COMMAND_HINT})")
    for m in _ENV_CMD_RE.finditer(text):
        env = _ENV_OK_RE.match(text, m.start())
        if env is None:
            add(m.start(), f"\\{m.group(1)} must be followed by a plain {{name}}")
        elif any(part in env.group(1).lower() for part in _ENV_BAD_PARTS):
            add(m.start(), f"the {env.group(1)} environment is not allowed")
    for m in re.finditer(r"~/|\.\./|\.\.\\", text):
        add(m.start(), "a path that starts with / or ~/ or contains ../ is not allowed")
    for m in _ABSOLUTE_RE.finditer(text):
        add(m.start(), "a path that starts with / or ~/ or contains ../ is not allowed")
    for m in _FILE_CMD_RE.finditer(text):
        arg = _FILE_ARG_RE.match(text, m.end())
        if arg is None or ".." in arg.group(2) or not arg.group(2).strip():
            add(m.start(), f"\\{m.group(1)} must be written as \\{m.group(1)}[options]{{plain-name}}")
        elif m.group(1) in _PACKAGE_COMMANDS:
            for name in (n.strip() for n in arg.group(2).split(",") if n.strip()):
                if name not in allowed:
                    add(m.start(), f"package '{name}' is not allowed ({_PACKAGE_HINT})")
    return sorted(problems, key=lambda p: int(p.split(":")[0].split()[1]))


def folder_problems(folder: Path) -> list[str]:
    """One line per file in the folder (recursively) that TeX could load by name or that
    could read outside it. Every .tex in it is scanned, not only the one being compiled."""
    folder = Path(folder)
    problems: list[str] = []
    allowed = allowed_packages(folder)
    commands = allowed_commands(folder)
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs.sort()
        for name in dirs + sorted(files):
            path = Path(root) / name
            rel = path.relative_to(folder)
            if os.path.islink(path):
                problems.append(f"{rel} is a link")
            elif path.is_dir():
                continue
            elif name.startswith("glyphtounicode"):
                problems.append(f"{rel} must not be named glyphtounicode")
            elif path.suffix.lower() not in ALLOWED_SUFFIXES:
                problems.append(f"{rel} is not an allowed file type (TeX could load it)")
            elif path.suffix.lower() == ".tex":
                text = path.read_text(encoding="utf-8", errors="replace")
                problems += [f"{rel}: {p}" for p in tex_problems(text, allowed, commands)]
    return problems


class BadArg(ValueError):
    """The argument isn't one .tex file directly inside a folder under out/."""


def target(arg: str, repo: Path = REPO) -> Path:
    """The file to compile, as an absolute path. Raises BadArg."""
    if not arg or arg.startswith("-"):
        raise BadArg("options are not accepted")
    repo = Path(repo).resolve()
    path = Path(os.path.normpath(repo / arg))  # collapses .. without following links
    try:
        parts = path.relative_to(repo).parts
    except ValueError:
        raise BadArg("the file must be inside this repo's out/ folder") from None
    if len(parts) != 3 or parts[0] != "out":
        raise BadArg("the file must be out/<folder>/<name>.tex")
    if path.suffix != ".tex":
        raise BadArg("the file must end in .tex")
    if not path.is_file():
        raise BadArg(f"no such file: {arg}")
    # a link must not lead out of out/ (out/ itself may be a link or a mount)
    if path.resolve().parent.parent != (repo / "out").resolve():
        raise BadArg("the file must be inside this repo's out/ folder")
    return path


def command(path: Path) -> list[str]:
    return ["tectonic", "--untrusted", "--outdir", str(path.parent), str(path)]


def main(argv: list[str] | None = None, repo: Path = REPO) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        path = target(argv[0], repo)
    except BadArg as e:
        print(f"compile_tex: {e}\n{USAGE}", file=sys.stderr)
        return 2
    problems = tex_problems(path.read_text(encoding="utf-8", errors="replace"),
                            allowed_packages(path.parent), allowed_commands(path.parent))
    problems += [p for p in folder_problems(path.parent) if not p.startswith(f"{path.name}: ")]
    if problems:
        for problem in problems:
            print(f"compile_tex: refused: {problem}", file=sys.stderr)
        return 2
    try:
        # output goes straight to the caller, so compile errors are visible
        return subprocess.run(command(path), cwd=str(repo), timeout=TIMEOUT_S).returncode
    except FileNotFoundError:
        print("compile_tex: tectonic isn't installed", file=sys.stderr)
        return 127
    except subprocess.TimeoutExpired:
        print(f"compile_tex: tectonic took longer than {TIMEOUT_S} s", file=sys.stderr)
        return 124


if __name__ == "__main__":
    sys.exit(main())
