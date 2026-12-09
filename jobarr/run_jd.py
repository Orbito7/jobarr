"""Read and replace the job description a run works from.

A run's JD is its inbox file, `jobs/inbox/<slug>.txt`: a `# jobhub intake` header, then the
description. Replacing it keeps the whole old file next to it as `<slug>.txt.prev`, so Undo can
put it back (and Undo is itself undoable: the two files swap). The saved copy the run made,
`<out folder>/jd.txt`, follows the edit (when it exists; its own `.prev` too), so a revise, the
extension's answers and the memory routing read the edited text. Retry re-queues the same
inbox file, so the edit is what the next run reads. The job's pasted cache is updated too
(`jd.store_pasted`), so a new Prepare on the job uses it. Stdlib only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from .intake import _BODY_MARK
from .logutil import log_action

MAX_CHARS = 100_000


class JdError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def inbox_file(cfg, run: dict) -> Path:
    """The run's inbox file, which must be a real file inside the jobs inbox."""
    inbox = Path(cfg.inbox_dir).resolve()
    rel = run.get("inbox_relpath") or ""
    path = (Path(cfg.repo_path) / rel).resolve() if rel else None
    if path is None or not path.is_relative_to(inbox) or not path.is_file() or path.suffix != ".txt":
        raise JdError("This run has no description file to edit.", 404)
    return path


def _split(text: str) -> tuple[str, str]:
    """(metadata header, description). The header is the `# jobhub intake` comment lines, up to
    the line that ends them; a file without that header is all description."""
    lines = text.split("\n")
    if lines and lines[0].strip() == "# jobhub intake":
        end = 0
        for i, line in enumerate(lines):
            if not line.startswith("#"):
                break
            end = i
            if line.startswith(_BODY_MARK):
                break
        return "\n".join(lines[: end + 1]), "\n".join(lines[end + 1:]).strip()
    return "", text.strip()


def _prev(path: Path) -> Path:
    return path.with_name(path.name + ".prev")


def _saved_copy(cfg, run: dict) -> Optional[Path]:
    """`<out folder>/jd.txt`, the copy a run saved of the posting, when it exists inside the repo."""
    rel = run.get("out_folder") or ""
    if not rel:
        return None
    root = Path(cfg.repo_path).resolve()
    path = (root / rel / "jd.txt").resolve()
    return path if path.is_relative_to(root) and path.is_file() else None


def read(cfg, run: dict) -> dict:
    path = inbox_file(cfg, run)
    return {"text": _split(path.read_text(encoding="utf-8"))[1], "has_prev": _prev(path).is_file()}


def _write(path: Path, content: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _with_body(old: str, text: str) -> str:
    """`old`'s metadata header followed by `text` (just `text` when the file has no header)."""
    head = _split(old)[0]
    return (head + "\n\n" if head else "") + text + "\n"


def clean(text: object) -> str:
    if not isinstance(text, str) or not text.strip():
        raise JdError("The description can't be empty.")
    text = text.replace("\r\n", "\n").strip()
    if len(text) > MAX_CHARS:
        raise JdError(f"The description is too long (over {MAX_CHARS:,} characters).", 413)
    return text


def replace(cfg, run: dict, text: object) -> str:
    """Replace the description, keeping the old file as `.prev`. Returns the stored text."""
    text = clean(text)
    path = inbox_file(cfg, run)
    old = path.read_text(encoding="utf-8")
    if _split(old)[1] == text:
        return text
    _write(_prev(path), old)
    _write(path, _with_body(old, text))
    saved = _saved_copy(cfg, run)
    if saved is not None:
        _write(_prev(saved), saved.read_text(encoding="utf-8"))
        _write(saved, text + "\n")
    log_action(cfg.log_path, "jd-edit", f"run={run['id']} path={path}")
    return text


def undo(cfg, run: dict) -> str:
    """Swap the file with its `.prev`. Returns the description now in the file."""
    path = inbox_file(cfg, run)
    prev = _prev(path)
    if not prev.is_file():
        raise JdError("There is no earlier description to restore.", 409)
    current, earlier = path.read_text(encoding="utf-8"), prev.read_text(encoding="utf-8")
    _write(path, earlier)
    _write(prev, current)
    saved = _saved_copy(cfg, run)
    if saved is not None and _prev(saved).is_file():
        now_text, before = saved.read_text(encoding="utf-8"), _prev(saved).read_text(encoding="utf-8")
        _write(saved, before)
        _write(_prev(saved), now_text)
    log_action(cfg.log_path, "jd-undo", f"run={run['id']} path={path}")
    return _split(earlier)[1]


def busy(conn, run: dict) -> Optional[int]:
    """The id of a queued or running run that uses this run's inbox file, else None."""
    row = conn.execute(
        "SELECT id FROM runs WHERE inbox_relpath=? AND status IN ('queued','running') LIMIT 1",
        (run["inbox_relpath"],)).fetchone()
    return row[0] if row else None
