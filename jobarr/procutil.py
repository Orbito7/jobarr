"""Process helpers shared by the worker and the resume gate. Stdlib only."""

from __future__ import annotations

import json
import os
import signal
import subprocess
from pathlib import Path

KILL_GRACE_S = 10


def sigkill_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def kill_group(proc: subprocess.Popen, grace: float = KILL_GRACE_S) -> None:
    """SIGTERM the group, wait for the leader, then always SIGKILL the group so
    descendants that ignore SIGTERM cannot survive."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    sigkill_group(proc.pid)
    proc.wait()


def last_line(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    except OSError:
        return ""
    return lines[-1].strip() if lines else ""


def result_event_error(path: Path) -> str:
    """The text of the last stream-json `result` event if it reports an error.
    Auth and usage-limit failures land there, not on stderr."""
    text = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("type") == "result":
                    res = ev.get("result")
                    text = res.strip() if ev.get("is_error") and isinstance(res, str) else ""
    except OSError:
        return ""
    lines = text.splitlines()
    return lines[0].strip()[:300] if lines else ""
