"""One-line append log for every write action (what, when, path/row)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path


def log_action(log_path: str, action: str, detail: str) -> None:
    """Append a single timestamped line. Never raises into the request path."""
    line = f"{datetime.now(timezone.utc).replace(microsecond=0).isoformat()}\t{action}\t{detail}\n"
    try:
        p = Path(log_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        # Logging must never break a write action.
        pass
