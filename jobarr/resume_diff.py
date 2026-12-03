"""What changed between two resume bodies, in plain words (grouped by section and entry), plus
the LaTeX diff behind "Show LaTeX". Works for by-hand edits, which have no summary. Stdlib only."""

from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Optional

from .resume_tex import normalize, plain, strip_comments, subheading_args

_STRUCTURAL = re.compile(
    r"^(?:\\(?:begin|end)\s*\{itemize\}(?:\[[^\]]*\])?|\\vspace\s*\{[^}]*\}"
    r"|\\resumeSubHeadingList(?:End)?)$")
_SECTION = re.compile(r"\\section\s*\{")

Key = tuple  # (section, entry or None)


def _blocks(body: str) -> dict:
    """{(section, entry): [normalised code lines]} in body order."""
    lines = normalize(body).split("\n")
    blocks: dict = {}
    section, entry = "", None
    skip = 0
    for i, raw in enumerate(lines):
        code = " ".join(strip_comments(raw).split())
        if skip and code.startswith("{"):
            skip -= 1
            continue
        skip = 0
        if not code:
            continue
        m = _SECTION.search(code)
        if m:
            section = plain(code[m.end() - 1:].split("}", 1)[0] + "}")
            entry = None
            blocks.setdefault((section, entry), [])
            continue
        if re.search(r"\\resumeSubheading(?![A-Za-z])", code):
            args = [plain(a) for a in subheading_args(lines, i)]
            entry = args[0] if args else ""
            if len(args) > 2 and args[2]:
                entry += " · " + args[2]
            blocks.setdefault((section, entry), [])
            skip = 2
            continue
        if _STRUCTURAL.match(code):
            continue
        blocks.setdefault((section, entry), []).append(code)
    return blocks


def changes(old_body: str, new_body: str) -> list[dict]:
    old, new = _blocks(old_body), _blocks(new_body)
    keys = list(new) + [k for k in old if k not in new]
    out = []
    for key in keys:
        a, b = old.get(key, []), new.get(key, [])
        added: list[str] = []
        removed: list[str] = []
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
            if tag in ("replace", "delete"):
                removed += a[i1:i2]
            if tag in ("replace", "insert"):
                added += b[j1:j2]
        moved = bool(added) and Counter(added) == Counter(removed)
        if moved:
            added, removed = [], []
        if not (added or removed or moved):
            continue
        out.append({"section": key[0], "entry": key[1], "added": [plain(x) for x in added],
                    "removed": [plain(x) for x in removed], "moved": moved})
    return out


def latex_diff(old: str, new: str) -> str:
    def lines(t: str) -> list[str]:
        t = normalize(t)
        return [ln + "\n" for ln in t.split("\n")] if t else []
    return "".join(difflib.unified_diff(lines(old), lines(new), "live", "draft", n=2))


def _entry_name(entry: Optional[str]) -> str:
    return (entry or "").split(" · ", 1)[0]


def probes(change_list: list[dict]) -> list[str]:
    """One search string per changed block, to find the PDF page it lands on."""
    out = []
    for c in change_list:
        if c.get("added"):
            out.append(" ".join(c["added"][0].split()[:6]))
        elif c.get("entry"):
            out.append(_entry_name(c["entry"]))
        else:
            out.append(c.get("section") or "")
    return [p for p in out if p]
