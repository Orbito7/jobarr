"""Why a run belongs in the Runs page's History instead of In progress.

Runs group by job (or by out folder when there is no job). Only the newest run of a
group can stay in progress; older ones are "older". A job marked applied or ignored
sends all its runs to History. The newest run also leaves when it was skipped or canceled.
"""

from __future__ import annotations

from typing import Optional

from . import db

_DONE_WITH = {"applied": "applied", "ignored": "removed"}
_LEAVES = {"skipped": "skipped", "canceled": "canceled"}


def _group(row: dict) -> tuple:
    key = (row.get("job_ats"), row.get("job_company"), row.get("job_id"))
    return key if all(key) else ("folder", row["out_folder"])


def reasons(db_path: str, rows: list[dict]) -> dict[int, Optional[str]]:
    """rows newest first; returns {run id: None | applied | removed | older | skipped | canceled}."""
    status: dict[tuple, str] = {}
    keys = {_group(r) for r in rows if r.get("job_ats") and r.get("job_company") and r.get("job_id")}
    if keys:
        conn = db.read_conn(db_path)
        try:
            for k in keys:
                job = db.get_job(conn, *k)
                status[k] = (job["user_status"] or "") if job is not None else ""
        finally:
            conn.close()
    seen: set[tuple] = set()
    out: dict[int, Optional[str]] = {}
    for r in rows:
        g = _group(r)
        done = _DONE_WITH.get(status.get(g, ""))
        if done:
            out[r["id"]] = done
        elif g in seen:
            out[r["id"]] = "older"
        else:
            out[r["id"]] = _LEAVES.get(r["status"])
        seen.add(g)
    return out
