"""The master resume as text: normalise, split into locked prefix / editable body / locked
suffix, splice a body back onto the live version, and the locked-mode rules (the command
allowlist and "every bullet has a role comment"). Stdlib only: the worker imports it."""

from __future__ import annotations

import hashlib
import re
from typing import Optional

MAX_BYTES = 1_000_000

ALLOWED_WORDS = frozenset({
    "item", "begin", "end", "vspace", "section", "resumeSubheading", "resumeSubHeadingList",
    "resumeSubHeadingListEnd", "textbf", "textit", "href", "small", "LARGE",
})
ALLOWED_SYMBOLS = frozenset("\\&%$#_{}")
ALLOWED_ENVS = frozenset({"itemize", "center"})

PASTE_MESSAGE = ("Paste only the part from the first \\section on. The preamble and header are "
                 "locked; Unlock layout to change them.")
_NOT_ALLOWED = "`{}` isn't allowed in a normal edit. Layout changes need Unlock layout."

_SECTION_LINE = re.compile(r"^[ \t]*\\section\b", re.M)
_END_DOC_LINE = re.compile(r"^[ \t]*\\end\s*\{document\}", re.M)
_TOKEN = re.compile(r"\\([A-Za-z]+|.)", re.S)
_ENV = re.compile(r"\\(?:begin|end)\s*\{([^}]*)\}")
_WHOLE_FILE = re.compile(r"\\documentclass\b|\\(?:begin|end)\s*\{document\}")
_ROLE = re.compile(r"^\s*%\s*---")
# hyperref reads an \href URL with %, # and ~ as plain characters, so a "comment" inside a
# URL is not one to TeX. Locked mode only allows plain URL characters there.
_HREF_URL = re.compile(r"\\href\s*\{([^}]*)\}?")
_URL_OK = re.compile(r"^[A-Za-z0-9:/._?=&+@-]*$")
TRAILING_COMMENT = "A % comment must be on its own line. Write \\% for a percent sign."


class TexError(ValueError):
    """The text can't be split into prefix / body / suffix."""


HEADER_BEGIN, HEADER_END = "% jobhub:header:begin", "% jobhub:header:end"
FOOTER_BEGIN, FOOTER_END = "% jobhub:footer:begin", "% jobhub:footer:end"
FOOTER_FILE = "footer.png"
FOOTER_LINE = r"\fancyfoot[L]{\raisebox{2pt}{\includegraphics[height=0.9cm]{footer.png}}}"
_INCLUDE_ARG = re.compile(r"(\\includegraphics\s*(?:\[[^\]]*\])?\s*\{)[^}]*(\})")
_BEGIN_DOC_LINE = re.compile(r"^[ \t]*\\begin\s*\{document\}", re.M)


_LINE_SEPS = re.compile("[\u2028\u2029\u0085\x0b\x0c]")


def normalize(text: str) -> str:
    """LF line ends. Other characters some engines treat as line ends become \\n too, so the
    scanner and TeX agree on where a % comment stops."""
    return _LINE_SEPS.sub("\n", text.replace("\r\n", "\n").replace("\r", "\n"))


def sha(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def split(full: str) -> tuple[str, str, str]:
    """(prefix, body, suffix): prefix ends before the line holding the first \\section, suffix
    starts at the line holding \\end{document}."""
    full = normalize(full)
    m = _SECTION_LINE.search(full)
    if not m:
        raise TexError("No \\section found")
    ends = list(_END_DOC_LINE.finditer(full))
    if not ends or ends[-1].start() < m.start():
        raise TexError("No \\end{document} found")
    a, b = m.start(), ends[-1].start()
    return full[:a], full[a:b], full[b:]


def splice(live_full: str, body: str) -> str:
    prefix, _, suffix = split(live_full)
    body = normalize(body)
    if not body.endswith("\n"):
        body += "\n"
    return prefix + body + suffix


def _comment_at(line: str) -> int:
    """Index of the first unescaped % in line, or -1."""
    i, n = 0, len(line)
    while i < n:
        if line[i] == "\\":
            i += 2
            continue
        if line[i] == "%":
            return i
        i += 1
    return -1


def strip_comments(text: str) -> str:
    """Drop each unescaped % to the end of its line (\\% is text, not a comment)."""
    out = []
    for line in text.split("\n"):
        i, n = 0, len(line)
        while i < n:
            c = line[i]
            if c == "\\":
                i += 2
                continue
            if c == "%":
                line = line[:i]
                break
            i += 1
        out.append(line)
    return "\n".join(out)


def scan_allowlist(body: str) -> list[str]:
    """Problems with a locked-mode body; [] means it only uses allowed commands."""
    body = normalize(body)
    code = strip_comments(body)
    if _WHOLE_FILE.search(code):
        return [PASTE_MESSAGE]
    problems: list[str] = []
    seen: set[str] = set()

    def bad(name: str) -> None:
        if name not in seen:
            seen.add(name)
            problems.append(_NOT_ALLOWED.format(name))

    if "^^" in body:
        bad("^^")
    # Comments only on their own line: TeX and this scanner then agree on what a comment is.
    for line in body.split("\n"):
        i = _comment_at(line)
        if i > 0 and line[:i].strip():
            problems.append(TRAILING_COMMENT)
            break
    for m in _HREF_URL.finditer(body):
        url = m.group(1)
        if not m.group(0).endswith("}") or not _URL_OK.match(url):
            problems.append(f"Link `{url.strip()[:60]}` can only use letters, digits and : / . _ ? = & + @ -")
    for m in _TOKEN.finditer(code):
        tok = m.group(1)
        ok = tok in ALLOWED_WORDS if tok[:1].isalpha() else tok in ALLOWED_SYMBOLS
        if not ok:
            bad("\\" + tok)
    for m in _ENV.finditer(code):
        name = m.group(1).strip()
        if name not in ALLOWED_ENVS:
            bad(f"\\begin{{{name}}}")
    return problems


def _first_group(text: str) -> Optional[str]:
    """The contents of the first balanced {...} group in text."""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    i = start
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    return None


def subheading_args(lines: list[str], i: int) -> list[str]:
    """Up to four {..} arguments of the \\resumeSubheading on lines[i] (they may continue on
    the following lines)."""
    rest = lines[i].split("\\resumeSubheading", 1)[1]
    text = "\n".join([rest] + lines[i + 1:i + 4])
    args: list[str] = []
    pos = 0
    while len(args) < 4:
        j = text.find("{", pos)
        if j < 0 or text[pos:j].strip():
            break
        g = _first_group(text[j:])
        if g is None:
            break
        args.append(g)
        pos = j + len(g) + 2
    return args


def role_comment_problems(body: str) -> list[str]:
    """Every \\item in a \\resumeSubheading entry's itemize needs a `% ---` role comment above
    it in that list. Lists outside an entry (Technical Skills) are exempt."""
    lines = normalize(body).split("\n")
    problems: list[str] = []
    entry: Optional[str] = None
    in_list = tagged = False
    for i, line in enumerate(lines):
        code = strip_comments(line)
        if re.search(r"\\section\b", code):
            entry, in_list = None, False
        if re.search(r"\\resumeSubheading(?![A-Za-z])", code):
            args = subheading_args(lines, i)
            entry = plain(args[0]) if args else "an entry"
        if re.search(r"\\begin\s*\{itemize\}", code):
            in_list, tagged = entry is not None, False
        if re.search(r"\\end\s*\{itemize\}", code):
            in_list = False
        if _ROLE.match(line):
            tagged = True
        if in_list and not tagged and re.search(r"\\item(?![A-Za-z])", code):
            problems.append(f"Bullet with no role comment under {entry}")
    return problems


def size_problem(text: str) -> Optional[str]:
    if len(text.encode("utf-8")) > MAX_BYTES:
        return "The resume is over 1 MB."
    return None


def plain(latex: str) -> str:
    """LaTeX to the words a reader sees (for change lists and page lookups)."""
    s = re.sub(r"\\href\s*\{[^}]*\}\s*\{", "{", latex)
    s = re.sub(r"\\text(?:bf|it)\s*\{", "{", s)
    s = s.replace("$|$", "|")
    s = s.replace("\\{", "\x01").replace("\\}", "\x02")
    s = re.sub(r"\\([&%$#_])", r"\1", s)
    s = s.replace("\\\\", " ")
    s = re.sub(r"\\[A-Za-z]+\*?", "", s)
    s = s.replace("{", "").replace("}", "").replace("\x01", "{").replace("\x02", "}")
    s = s.replace("---", "—").replace("--", "–").replace("~", " ")
    return " ".join(s.split())


def _marker_rows(lines: list[str]) -> Optional[dict]:
    """Line index of each marker when all four are present once, each alone on its line, each
    begin before its end and the two blocks not overlapping; else None."""
    names = (HEADER_BEGIN, HEADER_END, FOOTER_BEGIN, FOOTER_END)
    rows = {}
    for n in names:
        hits = [i for i, ln in enumerate(lines) if ln.strip() == n]
        if len(hits) != 1:
            return None
        rows[n] = hits[0]
    if any(n.strip() in ln for ln in lines for n in names if ln.strip() != n):
        return None
    if not (rows[HEADER_BEGIN] < rows[HEADER_END] and rows[FOOTER_BEGIN] < rows[FOOTER_END]):
        return None
    h, f = (rows[HEADER_BEGIN], rows[HEADER_END]), (rows[FOOTER_BEGIN], rows[FOOTER_END])
    if not (h[1] < f[0] or f[1] < h[0]):
        return None
    return rows


def has_blocks(full: str) -> bool:
    return _marker_rows(normalize(full).split("\n")) is not None


def mark_blocks(full: str) -> str:
    """Wrap the header (the first center block between \\begin{document} and the first
    \\section) and the footer line (\\fancyfoot with \\includegraphics) in marker lines, and
    point the footer image at footer.png. Already-marked text comes back unchanged."""
    full = normalize(full)
    if has_blocks(full):
        return full
    lines = full.split("\n")
    for m in (HEADER_BEGIN, HEADER_END, FOOTER_BEGIN, FOOTER_END):
        if any(m in ln for ln in lines):
            raise TexError(f"The file already has a `{m}` marker but not all four, each once on its "
                           "own line; remove the stray resume marker lines (`% jobhub:...`) and try again.")
    doc = _BEGIN_DOC_LINE.search(full)
    sec = _SECTION_LINE.search(full)
    if not doc or not sec or sec.start() < doc.start():
        raise TexError("Can't find the header: no \\begin{document} before the first \\section")
    first = full.count("\n", 0, doc.start()) + 1
    last = full.count("\n", 0, sec.start())
    b = e = None
    for i in range(first, last):
        code = strip_comments(lines[i])
        if b is None and re.search(r"\\begin\s*\{center\}", code):
            b = i
        if b is not None and re.search(r"\\end\s*\{center\}", code):
            e = i
            break
    if b is None or e is None:
        raise TexError("Can't find the header: no \\begin{center} ... \\end{center} block "
                       "before the first \\section")
    feet = [i for i, ln in enumerate(lines)
            if "\\fancyfoot" in strip_comments(ln) and "\\includegraphics" in strip_comments(ln)]
    if not feet:
        raise TexError("Can't find the footer line: no \\fancyfoot line with \\includegraphics")
    if len(feet) > 1:
        raise TexError(f"Found {len(feet)} footer lines (\\fancyfoot with \\includegraphics, on "
                       f"lines {', '.join(str(i + 1) for i in feet)}); keep only one.")
    f = feet[0]
    lines[f] = _INCLUDE_ARG.sub(lambda m: m.group(1) + FOOTER_FILE + m.group(2), lines[f], count=1)
    out = []
    for i, ln in enumerate(lines):
        if i == b:
            out.append(HEADER_BEGIN)
        if i == f:
            out.append(FOOTER_BEGIN)
        out.append(ln)
        if i == e:
            out.append(HEADER_END)
        if i == f:
            out.append(FOOTER_END)
    result = "\n".join(out)
    if not has_blocks(result):
        raise TexError("Couldn't place the header and footer markers cleanly.")
    return result


def fill(full: str, header: str, footer: bool) -> str:
    """Replace the contents of both blocks: `header` in the header block, the footer line (or
    nothing) in the footer block. A file without the blocks comes back normalised, unchanged."""
    full = normalize(full)
    lines = full.split("\n")
    rows = _marker_rows(lines)
    if rows is None:
        return full
    header = normalize(header)
    if not header.endswith("\n"):
        header += "\n"
    new_header = header.split("\n")[:-1]
    new_footer = [FOOTER_LINE] if footer else []
    out: list[str] = []
    i = 0
    while i < len(lines):
        out.append(lines[i])
        for begin, end, new in ((HEADER_BEGIN, HEADER_END, new_header),
                                (FOOTER_BEGIN, FOOTER_END, new_footer)):
            if i == rows[begin]:
                out.extend(new)
                i = rows[end] - 1
        i += 1
    return "\n".join(out)
