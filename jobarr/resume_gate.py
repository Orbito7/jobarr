"""The check gate every resume draft passes before Approve, run by the worker (it has tectonic
and poppler). Never trusted to Claude. Stdlib only.

Order: size, then the text rules (allowlist in locked mode, role comments), and only then a
sandboxed compile in a fresh temp dir holding just resume.tex and the footer image. Then page count,
the footer image, page images for the browser and the pages the change landed on."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from . import plugins, procutil
from .resume_diff import changes, probes
from .resume_tex import (FOOTER_FILE, TexError, has_blocks, role_comment_problems, scan_allowlist,
                         size_problem, split)

DPI = "110"
ABOVE_SECTION = "Start the text at the first \\section."
NEED_BLOCKS = "Keep the two resume marker blocks (`% jobhub:header` and `% jobhub:footer`); Jobarr fills them in."
LOCKED = "The preamble and header are locked; Unlock layout to change them."


def default_runner(argv: list, *, timeout: float, cwd: Optional[str] = None) -> subprocess.CompletedProcess:
    """Run a tool in its own process group; on timeout kill the whole group and re-raise."""
    proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, errors="replace", start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        procutil.sigkill_group(proc.pid)
        proc.communicate()
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


class _Stop(Exception):
    def __init__(self, problem: str):
        self.problem = problem


def _has_page1_image(listing: str) -> bool:
    for line in listing.splitlines():
        cols = line.split()
        if cols and cols[0] == "1" and len(cols) > 2:
            return True
    return False


def _compile_error(stderr: str) -> str:
    for line in (stderr or "").splitlines():
        if line.strip().lower().startswith("error"):
            return f"Doesn't compile: {line.strip()}"
    return "Doesn't compile."


def page_count_images(out_dir: Path) -> int:
    return len(list(Path(out_dir).glob("page-*.png")))


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def tailoring_problems(content: str, repo_path: Optional[Path]) -> list:
    """What compile_tex.py would refuse in this master once it is staged read-only into a
    tailoring run (a refused master would break every run). [] when the script is missing."""
    if repo_path is None:
        return []
    script = Path(repo_path) / "scripts" / "compile_tex.py"
    if not script.is_file():
        return []
    spec = importlib.util.spec_from_file_location("gate_compile_tex", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    allowed = set(module.BASE_PACKAGES) | module.packages_in(content)
    commands = set(module.BASE_COMMANDS) | module.commands_in(content)
    letter = Path(repo_path) / "prompts" / "letter-template.tex"
    if letter.is_file():
        letter_text = letter.read_text(encoding="utf-8", errors="replace")
        allowed |= module.packages_in(letter_text)
        commands |= module.commands_in(letter_text)
    return [f"The tailoring check would refuse this master: {p}"
            for p in module.tex_problems(content, frozenset(allowed), frozenset(commands))]


def run_gate(content: str, *, base_content: str, unlocked: bool, footer_png: Optional[Path],
             out_dir: Path, runner=default_runner, timeout_s: float = 90,
             repo_path: Optional[Path] = None) -> dict:
    res = {"ok": False, "problems": [], "compiles": False, "pages": None, "footer": None,
           "tagged": True, "layout_changed": False, "changed_pages": [], "page_images": 0}
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    def call(argv: list, timeout: float = 60) -> subprocess.CompletedProcess:
        try:
            return runner(argv, timeout=timeout)
        except FileNotFoundError:
            raise _Stop(f"{argv[0]} isn't installed on the worker.")
        except subprocess.TimeoutExpired:
            if argv[0] == "tectonic":
                raise _Stop(f"Compiling took too long (over {timeout_s:g} s).")
            raise _Stop(f"{argv[0]} took too long.")

    # --- text rules (no compile when any fails)
    too_big = size_problem(content)
    if too_big:
        res["problems"] = [too_big]
        return res
    try:
        prefix, body, suffix = split(content)
        bprefix, bbody, bsuffix = split(base_content)
    except TexError:
        res["problems"] = ["Can't find \\section or \\end{document}."]
        return res
    refused = tailoring_problems(content, repo_path)
    if refused:
        res["problems"] = refused
        return res
    if not unlocked:
        # The locked parts are the base's, byte for byte; everything between them is checked
        # (text placed above the body's first \section would otherwise re-split as "prefix").
        if not (content.startswith(bprefix) and content.endswith(bsuffix)) \
                or len(content) < len(bprefix) + len(bsuffix):
            res["problems"] = [LOCKED]
            return res
        body = content[len(bprefix):len(content) - len(bsuffix)]
    problems = [] if unlocked else scan_allowlist(body)
    if has_blocks(base_content) and not has_blocks(content):
        problems = [NEED_BLOCKS]
    if not unlocked and not problems:
        # Text above the body's first \section would re-split into the locked header.
        above = prefix[len(bprefix):] if prefix.startswith(bprefix) else prefix
        if any(ln.strip() and not ln.lstrip().startswith("%") for ln in above.split("\n")):
            problems = [ABOVE_SECTION]
    if not problems:
        tags = role_comment_problems(body)
        res["tagged"] = not tags
        problems = tags
    res["layout_changed"] = bool(unlocked) and (prefix != bprefix or suffix != bsuffix)
    if problems:
        res["problems"] = problems
        return res

    # --- compile in a fresh sandbox dir
    tmp = Path(tempfile.mkdtemp(prefix="resume-gate-"))
    try:
        (tmp / "resume.tex").write_text(content, encoding="utf-8")
        if footer_png is not None:
            shutil.copyfile(footer_png, tmp / FOOTER_FILE)
            for name in plugins.footer_aliases():
                shutil.copyfile(footer_png, tmp / name)
        p = call(["tectonic", "--untrusted", "--only-cached", "--outdir", str(tmp),
                  str(tmp / "resume.tex")], timeout=timeout_s)
        if p.returncode != 0 or not (tmp / "resume.pdf").is_file():
            raise _Stop(_compile_error(p.stderr))
        res["compiles"] = True
        pdf = out_dir / "resume.pdf"
        shutil.copyfile(tmp / "resume.pdf", pdf)

        info = call(["pdfinfo", str(pdf)])
        m = re.search(r"^Pages:\s+(\d+)", info.stdout or "", re.M)
        res["pages"] = int(m.group(1)) if m else None
        images = call(["pdfimages", "-list", str(pdf)])
        res["footer"] = footer_png is None or (
            images.returncode == 0 and _has_page1_image(images.stdout or ""))

        call(["pdftoppm", "-png", "-r", DPI, str(pdf), str(out_dir / "page")])
        for img in out_dir.glob("page-*.png"):
            n = int(img.stem.split("-", 1)[1])
            if img.name != f"page-{n}.png":
                img.rename(out_dir / f"page-{n}.png")
        res["page_images"] = page_count_images(out_dir)

        wanted = [_squash(x) for x in probes(changes(bbody, body))]
        found: set = set()
        if wanted and res["pages"]:
            for n in range(1, res["pages"] + 1):
                text = _squash(call(["pdftotext", "-f", str(n), "-l", str(n), "-layout",
                                     str(pdf), "-"]).stdout or "")
                if any(w and w in text for w in wanted):
                    found.add(n)
        res["changed_pages"] = sorted(found) or [1]

        if res["footer"] is not True:
            raise _Stop("The footer image is missing on page 1.")
    except _Stop as e:
        res["problems"] = [e.problem]
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    res["ok"] = True
    return res
