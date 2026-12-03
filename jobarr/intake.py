"""Create the JD intake file the tailoring automation reads.

The workflow's convention: a flat text file at
`jobs/inbox/<slug>.txt`, which is exactly the argument passed to `/apply-auto`. We
never overwrite: on collision the filename gets `-2`, `-3`, ... . Pasting the same
JD again (same company, title and body) reuses the file already there. A small
metadata header is written as `#`-comment lines above the JD so the automation
treats it as metadata, not job requirements.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import runs
from .jd import slugify
from .logutil import log_action


@dataclass
class IntakeResult:
    path: str          # absolute path written
    slug: str          # slug actually used (may carry a -2 suffix)
    relpath: str       # path relative to the jobHunt repo root
    needs_paste: bool   # True when only a placeholder JD was written
    reused: bool = False  # an existing file with the same JD was returned, nothing written


def _unique_path(inbox_dir: Path, slug: str) -> tuple[Path, str]:
    candidate = inbox_dir / f"{slug}.txt"
    if not candidate.exists():
        return candidate, slug
    i = 2
    while True:
        alt_slug = f"{slug}-{i}"
        candidate = inbox_dir / f"{alt_slug}.txt"
        if not candidate.exists():
            return candidate, alt_slug
        i += 1


def _one_line(value: str) -> str:
    """Header values are one line: a line break in a title can't add header lines."""
    return " ".join(str(value or "").split())


def _header(company: str, title: str, url: str, source: str) -> str:
    lines = [
        "# jobhub intake",
        f"# company: {_one_line(company)}",
        f"# title: {_one_line(title)}",
        f"# url: {_one_line(url) or '(none)'}",
        f"# date: {date.today().isoformat()}",
        f"# source: {_one_line(source)}",
        "# ---------------------------------------------------------------------------",
        "# Lines above are metadata added by jobhub. The job description follows.",
    ]
    return "\n".join(lines)


_HEADER_KEYS = ("company", "title", "url")
_BODY_MARK = "# Lines above are metadata"


def _body(text: str) -> str:
    """The JD after the metadata header, whitespace-trimmed (the whole text when there is
    no header)."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith(_BODY_MARK):
            return "\n".join(lines[i + 1:]).strip()
    return text.strip()


# A re-run may reuse a folder only after runs that ended without usable output.
_REUSABLE = ("failed", "skipped", "canceled")


def _folder_free(cfg, stem: str) -> bool:
    """True when no run in out/<stem> is queued, running or done: a new apply run there
    recompiles in place, so it must never overwrite PDFs autopilot may still send."""
    try:
        conn = runs.connect(cfg.runs.runs_db)
    except Exception:  # noqa: BLE001 - can't tell: don't reuse
        return False
    try:
        marks = ",".join("?" * len(_REUSABLE))
        row = conn.execute(f"SELECT 1 FROM runs WHERE out_folder=? AND status NOT IN ({marks}) LIMIT 1",
                           ("out/" + stem, *_REUSABLE)).fetchone()
        return row is None
    except Exception:  # noqa: BLE001
        return False
    finally:
        conn.close()


def _existing(cfg, inbox_dir: Path, slug: str, company: str, title: str, jd_text: str):
    """(path, slug) of an inbox file for the same company, title and JD body whose folder a
    new run may reuse, if any."""
    want = jd_text.strip()
    names = [f"{slug}.txt"] + sorted(p.name for p in inbox_dir.glob(f"{slug}-*.txt"))
    for name in names:
        path = inbox_dir / name
        if not path.is_file():
            continue
        head = read_header(str(path))
        if head.get("company") != company or head.get("title") != title:
            continue
        try:
            stem = name[: -len(".txt")]
            if _body(path.read_text(encoding="utf-8")) == want and _folder_free(cfg, stem):
                return path, stem
        except (OSError, UnicodeDecodeError):
            continue
    return None


def read_header(path: str) -> dict[str, str]:
    """The `company` / `title` / `url` of a jobhub intake header (the leading
    `# key: value` lines). Empty dict for a file without one or that can't be
    read. A `(none)` url reads back as ""."""
    out: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as f:
            first = f.readline()
            if first.strip() != "# jobhub intake":
                return {}
            for line in f:
                if not line.startswith("#"):
                    break
                key, sep, value = line[1:].strip().partition(": ")
                if sep and key in _HEADER_KEYS and key not in out:
                    out[key] = value.strip()
    except (OSError, UnicodeDecodeError):
        return {}
    if out.get("url") == "(none)":
        out["url"] = ""
    return out


def create_intake(
    cfg,
    company: str,
    title: str,
    url: str,
    jd_text: str,
    source: str,
    needs_paste: bool = False,
) -> IntakeResult:
    """Write jobs/inbox/<slug>.txt (never overwriting; the same JD pasted again reuses its
    file) and return where it went.
    Logs one line. Does NOT touch the tracker; a finished headless run records that row."""
    inbox_dir = Path(cfg.inbox_dir)
    inbox_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify(company, title)
    found = _existing(cfg, inbox_dir, slug, company, title, jd_text)
    if found:
        path, used_slug = found
    else:
        path, used_slug = _unique_path(inbox_dir, slug)
        body = jd_text if jd_text.endswith("\n") else jd_text + "\n"
        content = _header(company, title, url, source) + "\n\n" + body
        path.write_text(content, encoding="utf-8")

    relpath = os.path.relpath(str(path), cfg.repo_path)

    log_action(
        cfg.log_path,
        "intake",
        f"slug={used_slug} source={source} needs_paste={needs_paste} reused={int(bool(found))} path={path}",
    )

    return IntakeResult(
        path=str(path),
        slug=used_slug,
        relpath=relpath,
        needs_paste=needs_paste,
        reused=bool(found),
    )
