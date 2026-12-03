"""A stand-in for the gate's tool runner (tectonic, pdfinfo, pdfimages, pdftoppm, pdftotext):
canned output, and the files those tools would write. Shared by the resume test suites."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

PDFIMAGES_HEADER = (
    "page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio\n"
    "--------------------------------------------------------------------------------------------\n"
)
COMPILE_ERROR = ("note: Running TeX ...\n"
                 "error: resume.tex:12: Undefined control sequence\n"
                 "error: halted on potentially-recoverable error as specified\n")


def make_runner(*, compile_ok=True, pages=3, footer=True, page_text=None, timeout_on=None,
                missing=None):
    """`page_text`: {page number: text pdftotext prints}. `timeout_on`: a tool name that raises
    TimeoutExpired. `missing`: a tool name that raises FileNotFoundError."""
    page_text = page_text or {}
    calls: list = []
    seen_dirs: list = []

    def run(argv, *, timeout, cwd=None):
        calls.append(list(argv))
        tool = argv[0]
        if tool == missing:
            raise FileNotFoundError(tool)
        if tool == timeout_on:
            raise subprocess.TimeoutExpired(argv, timeout)
        out, err, code = "", "", 0
        if tool == "tectonic":
            outdir = Path(argv[argv.index("--outdir") + 1])
            seen_dirs.append(sorted(os.listdir(outdir)))
            if compile_ok:
                (outdir / "resume.pdf").write_bytes(b"%PDF-fake")
            else:
                err, code = COMPILE_ERROR, 1
        elif tool == "pdfinfo":
            out = f"Title: x\nPages:          {pages}\n"
        elif tool == "pdfimages":
            out = PDFIMAGES_HEADER + (
                "   1     0 image     600   120  rgb     3   8  image  no         9  0   150   150 12K 5%\n"
                if footer else "")
        elif tool == "pdftoppm":
            prefix = argv[-1]
            width = len(str(pages)) if pages >= 10 else 1
            for n in range(1, pages + 1):
                Path(f"{prefix}-{str(n).zfill(width)}.png").write_bytes(b"png%d" % n)
        elif tool == "pdftotext":
            n = int(argv[argv.index("-f") + 1])
            out = page_text.get(n, "")
        return subprocess.CompletedProcess(argv, code, stdout=out, stderr=err)

    run.calls = calls
    run.seen_dirs = seen_dirs
    return run


JORDAN = {"full_name": "Jordan Avery", "email": "jordan.avery@example.com", "phone": "555-010-0199",
          "links": ["https://example.com", "https://linkedin.com/in/jordan-avery",
                    "https://github.com/jordan-avery"]}

SAMPLE_FOOTER_ALIAS = "badge.png"

_SAMPLE = r"""\documentclass[letterpaper,11pt]{article}
\usepackage{fancyhdr}
\pagestyle{fancy}
\fancyhf{}
\fancyfoot[L]{\raisebox{2pt}{\includegraphics[height=0.9cm]{LEGACY_IMAGE}}}
\addtolength{\textheight}{1.0in}

\begin{document}

%==================== HEADER ====================

\begin{center}
  {\LARGE \textbf{Old Name}} \\
  \small old@example.com
\end{center}

%==================== SKILLS ====================

\section{Technical Skills}
Python, TeX

\end{document}
"""


def sample_unmarked() -> str:
    """A small made-up resume in the template's shape, with no jobhub markers."""
    return _SAMPLE.replace("LEGACY_IMAGE", SAMPLE_FOOTER_ALIAS)


def sample_marked() -> str:
    from jobarr import profile, resume_tex
    return resume_tex.fill(resume_tex.mark_blocks(sample_unmarked()), profile.render_header(JORDAN), True)
