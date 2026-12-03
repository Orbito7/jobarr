"""Turn the worker's raw `claude --output-format stream-json --verbose` log
(`<runs_dir>/<id>.jsonl`, one JSON object per line) into short human lines for
the phone's live log."""

from __future__ import annotations

import json
import os
from typing import Optional

_FILE_TOOLS = ("Read", "Write", "Edit")


def _tool_line(block: dict) -> str:
    name = str(block.get("name") or "tool")
    args = block.get("input") if isinstance(block.get("input"), dict) else {}
    arg = ""
    if name == "Bash":
        arg = str(args.get("command") or "").replace("\n", " ")[:80]
    elif name in _FILE_TOOLS:
        arg = os.path.basename(str(args.get("file_path") or ""))
    return f"→ {name} {arg}" if arg else f"→ {name}"


def summarize(line: str) -> Optional[str]:
    """One display line for a stream-json event, or None to skip it."""
    try:
        event = json.loads(line)
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    if kind == "result":
        return f"finished ({event.get('subtype') or 'unknown'})"
    if kind != "assistant":
        return None
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return None
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            text = str(block.get("text") or "").strip()
            if text:
                return text[:200]
        elif block.get("type") == "tool_use":
            return _tool_line(block)
    return None


def read_log(path: str, after: int) -> tuple[list[str], int]:
    """Summaries of the raw lines from index `after` on, plus the raw count of
    complete lines. A trailing line without a newline is still being written,
    so it is left for the next poll."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return [], after
    raw = data.split(b"\n")[:-1]  # drop the unterminated tail (or b"")
    out = []
    for b in raw[max(after, 0):]:
        s = summarize(b.decode("utf-8", errors="replace"))
        if s is not None:
            out.append(s)
    return out, len(raw)
