"""Where a run's job posting lives, for the Runs and Tracker links.

Feed jobs carry their URL in jobwatch's database; pasted jobs carry it in the
inbox file's header. A job whose source is a loaded adapter gets no link from either:
its stored URL is the adapter's (often a page behind a login).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from . import plugins


def http_url(value: object) -> Optional[str]:
    """The stripped value when it is an http(s) link, else None."""
    if not isinstance(value, str):
        return None
    v = value.strip()
    return v if v.lower().startswith(("http://", "https://")) else None

def header_url(path: str) -> Optional[str]:
    """The `# url:` of a jobhub intake header, or None. Stdlib only (the worker runs
    without jobwatch). `(none)`, a missing file or a missing header give None."""
    try:
        with open(path, encoding="utf-8") as f:
            if f.readline().strip() != "# jobhub intake":
                return None
            for line in f:
                if not line.startswith("#"):
                    break
                key, sep, value = line[1:].strip().partition(": ")
                if sep and key == "url":
                    return http_url(value)
    except (OSError, UnicodeDecodeError):
        return None
    return None


def run_urls(cfg, rows: list[dict]) -> dict[int, Optional[str]]:
    """Run id -> posting URL (or None). One jobwatch connection for the whole call."""
    out: dict[int, Optional[str]] = {}
    owned = {x.key for x in plugins.current().extension_sources()}
    conn = None
    tried = False
    try:
        for r in rows:
            ats = r.get("job_ats")
            if ats in owned:
                out[r["id"]] = None
            elif ats:
                if not tried:
                    tried = True
                    from . import db  # lazy: the worker must import without jobwatch
                    try:
                        conn = db.read_conn(cfg.db_path)
                    except (sqlite3.Error, OSError):
                        conn = None
                url = None
                if conn is not None:
                    try:
                        job = db.get_job(conn, ats, r.get("job_company"), r.get("job_id"))
                    except sqlite3.Error:
                        job = None
                    url = job["url"] if job is not None else None
                out[r["id"]] = http_url(url)
            else:
                rel = r.get("inbox_relpath")
                out[r["id"]] = header_url(str(Path(cfg.repo_path) / rel)) if rel else None
    finally:
        if conn is not None:
            conn.close()
    return out
