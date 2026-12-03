"""The Home page summary: where applications stand for a range, who hasn't replied,
applications per week, and what needs the user now.

Ranges and weeks count by the server's local date of `applied_at` (stored UTC).
Only sent rows (applied or later) count; `prepared` never does.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import applications as apps
from . import ready as ready_mod
from . import autopilot, plugins

RANGES = {"week": 7, "month": 30, "all": None}
_ORDER = ("applied", "ghosted", "rejected", "closed", "withdrew", "OA", "interview", "offer",
          "declined")


def _local_day(ts: str) -> date:
    return datetime.fromisoformat(ts).astimezone().date()


def _todo(cfg, conn, sent: list[dict]) -> dict:
    # no adapter rows in the queue: both lists are empty
    reg = plugins.current()
    needs = autopilot.needs_answers(cfg, conn, registry=reg)
    attention = autopilot.attention(cfg, conn, registry=reg)
    low_fit = sum(1 for a in attention if a.get("status") == "low_fit")
    held = sum(1 for a in attention if a.get("status") == "held_up")
    ready = len(ready_mod.ready_to_apply(cfg, conn))
    pick = lambda s: [{"id": r["id"], "company": r["company"], "role": r["role"]}  # noqa: E731
                      for r in sent if r["status"] == s]
    return {"needs_answers": needs, "ready": ready, "oa": pick("OA"),
            "interview": pick("interview"), "low_fit": low_fit, "held_up": held}


def summary(cfg, conn, range_: str, today: date) -> dict:
    if range_ not in RANGES:
        raise ValueError(f"Unknown range: {range_}")
    apps.ensure_table(conn)
    marks = ",".join("?" * len(apps.SENT))
    sent = [dict(r) for r in conn.execute(
        f"SELECT * FROM applications WHERE archived=0 AND status IN ({marks})"
        " AND applied_at IS NOT NULL ORDER BY applied_at, id", apps.SENT)]
    for r in sent:
        r["_day"] = _local_day(r["applied_at"])
    days = RANGES[range_]
    in_range = [r for r in sent if days is None or r["_day"] > today - timedelta(days=days)]
    week = [r for r in sent if r["_day"] > today - timedelta(days=7)]
    waiting = [r for r in sent if r["status"] == "applied"]
    weeks = []
    for k in range(7, -1, -1):
        end = today - timedelta(days=7 * k)
        start = end - timedelta(days=6)
        weeks.append({"start": start.isoformat(),
                      "count": sum(1 for r in sent if start <= r["_day"] <= end)})
    clean = lambda rows: [{k: v for k, v in r.items() if k != "_day"} for r in rows]  # noqa: E731
    return {
        "range": range_,
        "since": min(r["_day"] for r in in_range).isoformat() if in_range else None,
        "headline": {
            "applications": len(in_range),
            "heard_back": sum(1 for r in in_range if r["status"] in apps.HEARD),
            "interviews": sum(1 for r in in_range if r["status"] in ("interview", "offer", "declined")),
            "this_week": len(week),
        },
        "statuses": [{"status": s, "count": sum(1 for r in in_range if r["status"] == s)}
                     for s in _ORDER],
        "waiting": {"total": len(waiting), "rows": clean(waiting[:5])},
        "weeks": weeks,
        "todo": _todo(cfg, conn, sent),
    }
