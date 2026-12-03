"""Run jobHunt's `scripts/check.py` on a finished run's out folder and turn what it reports
into short warning strings for the Run page. Stdlib only (the worker imports it).

Warnings hold a run back from being submitted automatically until the user clicks
"Looks fine". So a check that could not run, or that did not look at the run's PDFs,
is itself a warning: it never passes silently."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Iterable

LINT = {
    "dash": "Em dash: {}",
    "phrase": "Banned phrase: {}",
    "number": "Number not in your resume, memory or the posting: {}",
}

COULD_NOT_RUN = "Check could not run: {}"
NOT_CHECKED = "{}: not checked (the check found no PDF with that name)"
UNKNOWN = "Check reported a problem it did not describe"


def _say(msg: str) -> None:
    print(f"worker check: {msg}", file=sys.stderr, flush=True)


def format_problems(data: dict) -> list[str]:
    out: list[str] = []
    for f in data.get("files") or []:
        name = f.get("file") or "?"
        pages = f.get("pages")
        if pages is None:
            out.append(f"{name}: page count unknown")
        elif isinstance(pages, int) and pages != 1:
            out.append(f"{name}: {pages} pages")
        expected = f.get("footer_expected") is not False  # absent (an old result) means expected
        if f.get("footer") is False and expected:
            out.append(f"{name}: no footer image")
        elif f.get("footer") is True and not expected:
            out.append(f"{name}: footer image present, but this application has none")
        elif f.get("footer") is None and f.get("kind") == "resume":
            out.append(f"{name}: footer not checked")
        tb, floor = f.get("text_bottom"), data.get("min_text_bottom")
        if (isinstance(tb, (int, float)) and isinstance(floor, (int, float))
                and not isinstance(tb, bool) and tb < floor):
            out.append(f"{name}: the bottom {round((1 - tb) * 100)}% of the page is empty")
        out += [f"Skills line wraps: {label}" for label in f.get("wrapped_skills") or []]
        out += [f"Layout changed: {line}" for line in f.get("layout") or []]
        for hit in f.get("lint") or []:
            fmt = LINT.get(hit.get("kind"))
            if fmt:
                out.append(fmt.format(hit.get("text", "")))
    return out


def run_check(repo_path: str, out_folder: str, timeout_s: float = 60,
              expect: Iterable[str] = ()) -> list[str]:
    """Warnings for one finished run. `expect` is the PDF file names the run's result
    names (resume and cover letter): each must appear in what the script checked."""
    script = Path(repo_path) / "scripts" / "check.py"
    if not script.is_file():
        _say(f"{script} not found")
        return [COULD_NOT_RUN.format("scripts/check.py not found")]
    try:
        p = subprocess.run([sys.executable, "scripts/check.py", out_folder], cwd=repo_path,
                           capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _say(f"timed out after {timeout_s:g} s")
        return [COULD_NOT_RUN.format(f"timed out after {timeout_s:g} s")]
    except OSError as e:
        _say(f"could not run: {e}")
        return [COULD_NOT_RUN.format(str(e)[:200])]
    try:
        data = json.loads(p.stdout)
    except ValueError:
        _say(f"exit {p.returncode}, no JSON output")
        return [COULD_NOT_RUN.format(f"no readable output (exit {p.returncode})")]
    if not isinstance(data, dict):
        _say("unexpected output")
        return [COULD_NOT_RUN.format("unexpected output")]
    out: list[str] = []
    if data.get("error"):
        _say(str(data["error"])[:200])
        out.append(COULD_NOT_RUN.format(str(data["error"])[:200]))
    out += format_problems(data)
    seen = {f.get("file") for f in data.get("files") or [] if isinstance(f, dict)}
    out += [NOT_CHECKED.format(name) for name in expect
            if isinstance(name, str) and name and name not in seen]
    if not out and data.get("ok") is False:
        out.append(UNKNOWN)
    return out
