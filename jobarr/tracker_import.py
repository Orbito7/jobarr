"""One-time import of jobHunt's applications.csv into the applications table, then a
backfill of applications Jobarr knows about that the CSV missed.

Idempotent: each CSV row gets an `import_ref`, and a re-run skips rows already
imported; backfill only adds what has no row yet.

CLI: `python -m jobarr.tracker_import <applications.csv> [--config PATH]`
"""

from __future__ import annotations

import csv
import hashlib
import re
import sys
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Optional

from . import applications as apps
from . import db, runs
from .config import load_config
from .slug import slugify

_RANK = {"declined": 7, "offer": 6, "interview": 5, "OA": 4, "rejected": 3, "ghosted": 3,
         "withdrew": 3, "closed": 3, "applied": 2, "prepared": 1, "": 0}
_LOG_RE = re.compile(r"^(\S+)\tuser_status\t(\S+) -> 'applied'\s*$")


def _norm(text: str) -> str:
    return slugify(text or "")


def _noon_utc(day: str) -> Optional[str]:
    try:
        d = datetime.strptime(day.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None
    local = datetime.combine(d, time(12, 0)).astimezone()
    return local.astimezone(timezone.utc).isoformat(timespec="seconds")


_AGGREGATORS = ("simplify",)


def _one(hits: list, role: str) -> Optional[dict]:
    """A single job from several candidates (e.g. an ATS job and its Simplify mirror
    share a URL): prefer the source ATS, then an exact title. None if still ambiguous."""
    if len(hits) > 1:
        direct = [h for h in hits if h["ats"] not in _AGGREGATORS]
        hits = direct or hits
    if len(hits) > 1:
        titled = [h for h in hits if _norm(h["title"]) == _norm(role)]
        hits = titled or hits
    return hits[0] if len(hits) == 1 else None


class _Jobs:
    """jobwatch jobs indexed for key resolution."""

    def __init__(self, rows: list):
        self.rows = rows
        self.by_url: dict[str, list] = {}
        for r in rows:
            if r["url"]:
                self.by_url.setdefault(r["url"], []).append(r)
        self.by_id: dict[str, list] = {}
        for r in rows:
            self.by_id.setdefault(r["job_id"], []).append(r)

    def resolve(self, value: str, company: str, role: str, source: str) -> Optional[dict]:
        value = (value or "").strip()
        if value and value in self.by_url:
            return _one(self.by_url[value], role)
        if value and value in self.by_id:
            hits = self.by_id[value]
            if len(hits) == 1:
                return hits[0]
            return None
        if value.startswith("http"):
            return None  # the CSV names its posting; don't guess another one
        comp, title = _norm(company), _norm(role)
        if not (comp and title):
            return None
        hits = [r for r in self.rows if _norm(r["company_name"]) == comp and _norm(r["title"]) == title]
        return _one(hits, role)


def _load_jobs(cfg) -> _Jobs:
    db.migrate(cfg.db_path)
    conn = db.read_conn(cfg.db_path)
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT ats, company, company_name, job_id, title, url, first_seen, user_status FROM jobs")]
    finally:
        conn.close()
    return _Jobs(rows)


def _import_ref(rec: list, seen: dict) -> str:
    text = "\x1f".join(rec)
    n = seen.get(text, 0)
    seen[text] = n + 1
    return hashlib.sha1(f"{text}\x1e{n}".encode()).hexdigest()


def _import_csv(conn, jobs: _Jobs, csv_path: str, summary: dict) -> None:
    with open(csv_path, newline="", encoding="utf-8") as f:
        records = list(csv.reader(f))
    if not records:
        return
    header, seen, pending = records[0], {}, []
    for rec in records[1:]:
        if not any(c.strip() for c in rec):
            continue
        summary["read"] += 1
        row = dict(zip(header, (rec + [""] * len(header))[: len(header)]))
        ref = _import_ref(rec, seen)
        if conn.execute("SELECT 1 FROM applications WHERE import_ref=?", (ref,)).fetchone():
            summary["skipped"] += 1
            continue
        status, notes = (row.get("status") or "").strip(), row.get("notes") or ""
        if status not in apps.STATUSES:
            notes, status = f"[status: {status}] {notes}", ""
        value = (row.get("posting_id_or_url") or "").strip()
        job = jobs.resolve(value, row.get("company", ""), row.get("role", ""), row.get("source", ""))
        if job is not None:
            key = apps.job_key(job["ats"], job["company"], job["job_id"])
            url = value if value.startswith("http") else job["url"]
        else:
            key = value if value.startswith("http") else None
            url = key
            if key is None:
                summary["unresolved"] += 1
                if value:  # keep the posting ID the CSV had, since nothing links it
                    notes = f"[posting: {value}] {notes}".rstrip()
        pending.append({"row": row, "ref": ref, "status": status, "notes": notes,
                        "key": key, "url": url, "when": _noon_utc(row.get("date", ""))})

    # one key per posting: the row furthest along keeps it (ties: newest date)
    groups: dict[str, list] = {}
    for p in pending:
        if p["key"]:
            groups.setdefault(p["key"], []).append(p)
    for key, group in groups.items():
        held = apps.find(conn, key)
        group.sort(key=lambda p: (_RANK[p["status"]], p["when"] or ""), reverse=True)
        keeper = None if held else group[0]
        for p in group:
            if p is not keeper:
                p["key"] = None
                p["collides"] = key
        if held or len(group) > 1:
            group[0]["collision_head"] = (key, held["id"] if held else None)

    conn.execute("BEGIN IMMEDIATE")
    try:
        ids = {}
        for p in pending:
            row, now = p["row"], runs._now()
            ids[id(p)] = apps._insert(
                conn, posting_key=p["key"], company=row.get("company", ""),
                role=row.get("role", ""), source=row.get("source", ""), posting_url=p["url"],
                status=p["status"], via="import", notes=p["notes"],
                created_at=p["when"] or now,
                applied_at=(p["when"] or now) if p["status"] in apps.STAMPS_APPLIED else None,
                import_ref=p["ref"])
            summary["imported"] += 1
        for key, group in groups.items():
            head = next((p for p in group if "collision_head" in p), None)
            if head is None:
                continue
            _, held_id = head["collision_head"]
            kept = held_id if held_id is not None else ids[id(group[0])]
            others = [ids[id(p)] for p in group if ids[id(p)] != kept]
            summary["collisions"].append({"posting_key": key, "kept_row": kept, "other_rows": others})
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _log_dates(cfg) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        lines = Path(cfg.log_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        m = _LOG_RE.match(line)
        if m:
            out[m.group(2)] = m.group(1)  # later lines win
    return out


def _run_dates(conn) -> dict[str, str]:
    out: dict[str, str] = {}
    for r in conn.execute(
            "SELECT job_ats, job_company, job_id, max(finished_at) AS f FROM runs"
            " WHERE status='done' AND job_ats IS NOT NULL AND finished_at IS NOT NULL"
            " GROUP BY job_ats, job_company, job_id"):
        out[apps.job_key(r["job_ats"], r["job_company"], r["job_id"])] = r["f"]
    return out


def _backfill(cfg, conn, jobs: _Jobs, summary: dict) -> None:
    from . import autopilot

    logs, run_dates = _log_dates(cfg), _run_dates(conn)
    by_key = {apps.job_key(j["ats"], j["company"], j["job_id"]): j for j in jobs.rows}
    by_source_id = {(j["ats"], j["job_id"]): j for j in jobs.rows}
    todo: dict[str, tuple] = {}
    for r in autopilot.applied(conn):
        job = by_source_id.get((r["source"], r["job_id"]))
        if job is None:
            summary["backfill_skipped"].append(r["job_id"])
            continue
        todo[apps.job_key(job["ats"], job["company"], job["job_id"])] = (job, r["updated_at"], "autoapply")
    for key, job in by_key.items():
        if job["user_status"] != "applied" or key in todo:
            continue
        if key in logs:
            todo[key] = (job, logs[key], "log")
        elif key in run_dates:
            todo[key] = (job, run_dates[key], "run")
        else:
            todo[key] = (job, job["first_seen"], "first_seen")
    for key, (job, when, source) in todo.items():
        existing = apps.find(conn, key)
        if existing is not None and existing["status"] in apps.SENT:
            continue
        app_id = apps.record_applied(conn, posting_key=key, company=job["company_name"] or "",
                                     role=job["title"] or "", source=job["ats"],
                                     posting_url=job["url"], via="backfill", at=when)
        if existing is not None:
            summary["advanced"] += 1
        else:
            summary["backfilled"].append({
                "id": app_id, "company": job["company_name"] or "", "role": job["title"] or "",
                "applied_at": when, "date_source": source,
                "estimated": source in ("run", "first_seen")})


def run_import(cfg, csv_path: str) -> dict:
    summary = {"read": 0, "imported": 0, "skipped": 0, "collisions": [], "unresolved": 0,
               "backfilled": [], "advanced": 0, "backfill_skipped": []}
    jobs = _load_jobs(cfg)
    conn = runs.connect(cfg.runs.runs_db)
    try:
        apps.ensure_table(conn)
        _import_csv(conn, jobs, csv_path, summary)
        _backfill(cfg, conn, jobs, summary)
    finally:
        conn.close()
    return summary


def _print(s: dict) -> None:
    print(f"CSV: read {s['read']}, imported {s['imported']}, skipped {s['skipped']} (already imported),"
          f" {s['unresolved']} with no matching job")
    for c in s["collisions"]:
        print(f"  duplicate posting {c['posting_key']}: kept row {c['kept_row']},"
              f" unlinked rows {', '.join(map(str, c['other_rows'])) or '-'} (tidy these in the Tracker)")
    print(f"Backfill: added {len(s['backfilled'])}, moved {s['advanced']} prepared rows to applied")
    for b in s["backfilled"]:
        flag = " (estimated date)" if b["estimated"] else ""
        print(f"  row {b['id']}: {b['company']} · {b['role']} applied {b['applied_at']}"
              f" from {b['date_source']}{flag}")
    if s["backfill_skipped"]:
        print(f"  skipped autopilot postings with no job record: {', '.join(s['backfill_skipped'])}")


def main(argv: list[str]) -> int:
    args, cfg_path = list(argv), None
    if "--config" in args:
        i = args.index("--config")
        cfg_path = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print("usage: python -m jobarr.tracker_import <applications.csv> [--config PATH]", file=sys.stderr)
        return 2
    _print(run_import(load_config(cfg_path), args[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
