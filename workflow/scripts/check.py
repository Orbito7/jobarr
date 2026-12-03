#!/usr/bin/env python3
"""Check a tailored output folder: pages, footer image (as <out folder>/profile.json says), Technical Skills wraps, layout vs the
masters (the resume's is <out folder>/master.tex and the letter's is <out folder>/letter-template.tex,
both written by Jobarr for the run), and lint (dashes, banned phrases, numbers with no source).

Usage (from the repo root): python3 scripts/check.py <out folder>

Prints one JSON object on stdout. Never edits a file. Exits 0 whenever it ran: problems are in
the JSON, not the exit code. Stdlib only.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

BANNED = [
    "I am excited to apply",
    "passionate about",
    "aligns perfectly",
    "leverage",
    "showcase",
    "I am confident that",
    "fast-paced environment",
]
SECTIONS = {"education", "technical experience", "technical projects", "additional experience",
            "experience", "projects", "technical skills"}
MONTHS = {"jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
          "january", "february", "march", "april", "june", "july", "august", "september",
          "october", "november", "december", "present"}
LAYOUT_KEYS = (r"\textheight", r"\titlespacing", r"\vspace", r"\usepackage", "margin", "geometry")
SUBHEADING = r"\newcommand{\resumeSubheading}"
MIN_TEXT_BOTTOM = 0.88  # page-1 text must reach this far down (fraction of page height); tuned on sample resumes (a full page reads about 0.95)


# ---- PDF tool output ----

def pages_from_pdfinfo(text: str) -> int | None:
    m = re.search(r"^Pages:\s+(\d+)", text, re.M)
    return int(m.group(1)) if m else None


def has_page1_image(pdfimages_list: str) -> bool:
    for line in pdfimages_list.splitlines():
        cols = line.split()
        if cols and cols[0] == "1" and len(cols) > 2:
            return True
    return False


def text_bottom(bbox_html: str) -> float | None:
    """How far down the first page its text reaches (largest word yMax / page height), from
    `pdftotext -bbox` output; None when there is no page or word, or the numbers don't parse."""
    m = re.search(r"<page\b[^>]*>(.*?)(?:</page>|\Z)", bbox_html, re.S)
    if not m:
        return None
    h = re.search(r'height="([^"]*)"', m.group(0).split(">", 1)[0])
    try:
        height = float(h.group(1)) if h else 0.0
        bottoms = [float(v) for v in re.findall(r'<word\b[^>]*\byMax="([^"]*)"', m.group(1))]
    except ValueError:
        return None
    if height <= 0 or not bottoms:
        return None
    return max(bottoms) / height


def _is_heading(raw: str) -> bool:
    s = raw.strip()
    if s.lower() in SECTIONS:
        return True
    # a non-indented title-like line (no bullet, comma or colon) starts the next section
    return (raw == raw.lstrip() and not s.startswith("•")
            and re.fullmatch(r"[A-Z][A-Za-z&]*( [A-Z&][A-Za-z&]*){0,3}", s) is not None)


def wrapped_skills(layout_text: str) -> list[str]:
    """Labels of Technical Skills bullets that run onto a second line."""
    lines = [ln.replace("\f", "") for ln in layout_text.splitlines()]
    try:
        start = next(i for i, ln in enumerate(lines) if re.fullmatch(r"\s*Technical Skills\s*", ln))
    except StopIteration:
        return []
    out: list[str] = []
    label = None
    for raw in lines[start + 1:]:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("•"):
            label = s.lstrip("•").strip().split(":", 1)[0].strip()
            continue
        if _is_heading(raw):
            break
        if label and label not in out:
            out.append(label)
    return out


# ---- layout ----

def _strip_comment(line: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", line).rstrip()


def _layout_entries(tex: str) -> list[str]:
    pre = tex.split(r"\begin{document}", 1)[0]
    lines = [_strip_comment(ln) for ln in pre.splitlines()]
    entries: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith(SUBHEADING):
            block, depth = [], 0
            while i < len(lines):
                block.append(lines[i].strip())
                depth += lines[i].count("{") - lines[i].count("}")
                i += 1
                if depth <= 0:
                    break
            entries.append(" ".join(b for b in block if b))
            continue
        if any(k in line for k in LAYOUT_KEYS):
            entries.append(" ".join(line.split()))
        i += 1
    return entries


def layout_diff(tex: str, master: str) -> list[str]:
    """Layout lines in `tex` that the master doesn't have (body text is ignored)."""
    have = set(_layout_entries(master))
    out = []
    for e in _layout_entries(tex):
        if e not in have:
            out.append(SUBHEADING + " block changed" if e.startswith(SUBHEADING) else e)
    return out


# ---- lint ----

NUM = re.compile(r"(?<![A-Za-z\d.])\$?\d[\d,]*(?:\.\d+)?[kK]?%?\+?")


def _norm(tok: str) -> str:
    t = tok.strip().replace("$", "").replace(",", "").replace("+", "").rstrip("%")
    if t[-1:] in "kK":
        t = t[:-1]
        try:
            t = str(int(float(t) * 1000))
        except ValueError:
            pass
    return t


def _date_word(tok: str) -> bool:
    t = tok.strip(".,;:()[]{}").lower()
    return t in MONTHS or re.fullmatch(r"(19|20)\d\d", t) is not None


def _range_end(tok: str) -> bool:
    """A number (or date word) on either side of a dash: "15--25", "4–6", "Sep 2026 -- Present"."""
    t = tok.strip(".,;:()[]{}$%+").lower()
    return _date_word(t) or re.fullmatch(r"\d[\d,.]*[kK]?", t) is not None


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def lint(text: str, sources: str, today: str) -> list[dict]:
    hits: list[dict] = []
    for m in re.finditer(r"—|(?<!-)---(?!-)", text):
        hits.append({"kind": "dash", "text": m.group(0), "line": _line_of(text, m.start())})
    for m in re.finditer(r"(\S+)\s*(–|(?<!-)--(?!-))\s*(\S+)", text):
        if not (_range_end(m.group(1)) and _range_end(m.group(3))):
            hits.append({"kind": "dash", "text": m.group(0), "line": _line_of(text, m.start(2))})
    for phrase in BANNED:
        stem = phrase[:-1] if " " not in phrase and phrase.endswith("e") else phrase
        for m in re.finditer(r"\b" + re.escape(stem), text, re.I):
            hits.append({"kind": "phrase", "text": phrase, "line": _line_of(text, m.start())})
    known = {_norm(t.group(0)) for t in NUM.finditer(sources)}
    today_parts = set(today.split("-"))
    for m in NUM.finditer(text):
        tok = m.group(0).rstrip(",")
        n = _norm(tok)
        if not n or n in known or n in today_parts:
            continue
        if re.fullmatch(r"\d", n) or re.fullmatch(r"20\d\d", n):
            continue
        hits.append({"kind": "number", "text": tok, "line": _line_of(text, m.start())})
    return sorted(hits, key=lambda h: h["line"])


def tex_body_text(tex: str) -> str:
    """The text after \\begin{document} with LaTeX markup removed; line numbers are kept."""
    head, sep, body = tex.partition(r"\begin{document}")
    if not sep:
        head, body = "", tex
    body = "\n".join(_strip_comment(ln) for ln in body.splitlines())
    body = re.sub(r"[\d.]+\\(?:textwidth|linewidth)", "", body)
    body = re.sub(r"-?\d+(?:\.\d+)?(?:pt|in|em|ex|cm|mm)\b", "", body)
    body = re.sub(r"\\href\{[^}]*\}", "", body)
    body = body.replace(r"\%", "%").replace(r"\&", "&").replace(r"\$", "$")
    body = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])?", " ", body)
    body = re.sub(r"[{}]", "", body)
    return "\n" * head.count("\n") + body


# ---- the folder ----

def _tool(run, argv: list[str], errors: list[str]) -> str | None:
    try:
        p = run(argv, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        msg = f"{argv[0]} not installed"
        if msg not in errors:
            errors.append(msg)
        return None
    except subprocess.TimeoutExpired:
        errors.append(f"{argv[0]} timed out on {Path(argv[-1]).name}")
        return None
    if p.returncode != 0:
        errors.append(f"{argv[0]} failed on {Path(argv[-2] if argv[-1] == '-' else argv[-1]).name}")
        return None
    return p.stdout


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def check_folder(repo: Path, folder: str, today: str | None = None, run=subprocess.run) -> dict:
    repo = Path(repo)
    parts = folder.rstrip("/").split("/")
    if len(parts) != 2 or parts[0] != "out" or parts[1] in ("", ".", ".."):
        return {"ok": False, "files": [], "error": "the folder must be out/<name>"}
    out_dir = repo / folder
    if not out_dir.is_dir():
        return {"ok": False, "files": [], "error": f"No such folder: {folder}"}
    try:
        raw = (out_dir / "profile.json").read_text(encoding="utf-8")
    except OSError:
        return {"ok": False, "files": [], "error": f"profile.json is missing from {folder}"}
    try:
        profile = json.loads(raw)
        short = profile["short_name"]
        want_footer = profile["footer"]
        if not isinstance(short, str) or not short.strip() or not isinstance(want_footer, bool):
            raise ValueError("bad short_name or footer")
        short = short.strip()
    except (ValueError, KeyError, TypeError):
        return {"ok": False, "files": [], "error": f"profile.json is invalid in {folder}"}
    today = today or date.today().isoformat()
    # The master is the run's snapshot of Jobarr's live version; never a copy under resume/ (no
    # fallback, so a stale copy can't drift in).
    master_tex = out_dir / "master.tex"
    sources = "\n".join(_read(p) for p in (master_tex, out_dir / "memory.md", out_dir / "jd.txt"))
    errors: list[str] = []
    files = []
    for pdf in sorted(out_dir.glob("*.pdf")):
        if pdf.name.endswith(".prev.pdf"):
            continue
        if pdf.name.startswith(f"{short}Resume"):
            kind, master = "resume", master_tex
        elif pdf.name.startswith(f"{short}CoverLetter"):
            kind, master = "cover", out_dir / "letter-template.tex"
        else:
            continue
        info = _tool(run, ["pdfinfo", str(pdf)], errors)
        # only the resume can carry the footer; the letter template has none
        images = _tool(run, ["pdfimages", "-list", str(pdf)], errors) if kind == "resume" else None
        f = {
            "file": pdf.name, "kind": kind,
            "pages": pages_from_pdfinfo(info) if info is not None else None,
            "footer": has_page1_image(images) if images is not None else None,
            "footer_expected": want_footer if kind == "resume" else None,
            "text_bottom": None,
            "wrapped_skills": [], "layout": [], "lint": [],
        }
        if kind == "resume":
            text = _tool(run, ["pdftotext", "-layout", str(pdf), "-"], errors)
            f["wrapped_skills"] = wrapped_skills(text) if text is not None else []
            # a failed measurement is None, not a check error
            bbox = _tool(run, ["pdftotext", "-f", "1", "-l", "1", "-bbox", str(pdf), "-"], [])
            tb = text_bottom(bbox) if bbox is not None else None
            f["text_bottom"] = round(tb, 3) if tb is not None else None
        tex = pdf.with_suffix(".tex")
        if tex.is_file() and master.is_file():
            f["layout"] = layout_diff(_read(tex), _read(master))
        if kind == "resume" and tex.is_file():
            f["lint"] = lint(tex_body_text(_read(tex)), sources, today)
        md = pdf.with_suffix(".md")
        if kind == "cover" and md.is_file():
            f["lint"] = lint(_read(md), sources, today)
        files.append(f)
    ok = not errors and all(
        f["pages"] == 1 and (f["kind"] != "resume" or f["footer"] is want_footer) and not f["wrapped_skills"] and not f["layout"] and not f["lint"]
        and not (f["text_bottom"] is not None and f["text_bottom"] < MIN_TEXT_BOTTOM)
        for f in files
    )
    res = {"ok": ok, "min_text_bottom": MIN_TEXT_BOTTOM, "files": files}
    if errors:
        res["error"] = "; ".join(errors)
    return res


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python3 scripts/check.py <out folder>", file=sys.stderr)
        return 2
    try:
        res = check_folder(Path.cwd(), argv[0])
    except Exception as e:  # noqa: BLE001 - report, don't crash the run
        print(json.dumps({"ok": False, "files": [], "error": f"check.py crashed: {e}"}))
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
