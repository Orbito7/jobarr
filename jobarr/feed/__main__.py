"""CLI entrypoint: `jobarr feed <command>` (also `python -m jobarr.feed` and `python -m jobwatch`)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import date
from pathlib import Path

from .. import plugins
from . import db, discover, notify, poller
from .config import find_target, load_companies, load_settings
from .filters import FilterConfigError, Filters, apply as apply_filters, load_filters


# The example config lives in the repo's feed/config folder, two levels above this package.
PROJECT_ROOT = Path(__file__).resolve().parents[2] / "feed"
DEFAULT_COMPANIES = str(PROJECT_ROOT / "config" / "companies.yml")
DEFAULT_FILTERS = str(PROJECT_ROOT / "config" / "filters.yml")
DEFAULT_SETTINGS = str(PROJECT_ROOT / "config" / "settings.yml")


def _truncate(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def _print_table(rows, filters_path: str, total_active: int) -> None:
    header = f"{'first_seen':<11}  {'company':<20}  {'title':<70}  {'location':<30}  url"
    print(header)
    print("-" * len(header))
    for row in rows:
        first_seen = (row["first_seen"] or "")[:10]
        print(
            f"{first_seen:<11}  "
            f"{_truncate(row['company_name'], 20):<20}  "
            f"{_truncate(row['title'], 70):<70}  "
            f"{_truncate(row['location'], 30):<30}  "
            f"{row['url']}"
        )
    label = f"filters: {filters_path}" if filters_path else "no filters"
    print(f"\nShowing {len(rows)} of {total_active} active jobs ({label})")


def cmd_poll(args) -> int:
    # First: a bad filters file must stop the run before anything is fetched or posted.
    filters = load_filters(args.filters)
    settings = load_settings(args.settings)
    registry = load_companies(args.companies)
    conn = db.connect(settings.db_path)
    reg = poller.load_plugins()

    source_count = len(registry.companies) + len(registry.feeds)

    def on_result(r):
        if r.ok:
            detail = f"{r.count} jobs, {r.elapsed:.0f}s"
            print(
                f"  ✓ {r.company_key}: {detail} "
                f"(+{r.inserted} new, {r.updated} updated, {r.closed} closed)"
            )
        else:
            print(f"  ✗ {r.company_key}: {r.error}  ({r.elapsed:.0f}s)")

    print(f"Polling {source_count} sources…")
    results = poller.poll_all(conn, registry, settings, on_result=on_result, reg=reg)
    ok_count = sum(1 for r in results if r.ok)
    print(f"Polled {ok_count}/{len(results)} sources OK")

    if getattr(args, "seed", False):
        seeded = db.get_unnotified(conn)
        db.mark_notified(conn, [(r["ats"], r["company"], r["job_id"]) for r in seeded])
        print(f"Seeded: marked {len(seeded)} job(s) as already announced; nothing posted.")
    else:
        # Notify
        unnotified = db.get_unnotified(conn)
        to_send = apply_filters(unnotified, filters)
        if not to_send:
            print("No unnotified jobs match current filters.")
        else:
            sent = notify.notify(settings.discord_webhook, to_send)
            if sent:
                db.mark_notified(conn, sent)
                print(f"Notified {len(sent)} job(s).")
            else:
                print("No notifications sent (webhook missing or send failed).")
    tried = [r for r in results if r.error != poller.SKIPPED_OFF]  # a switched-off plug-in is not a failure
    if tried and ok_count == 0:
        print("error: no source could be polled")
        return 1
    return 0


def cmd_list(args) -> int:
    settings = load_settings(args.settings)
    conn = db.connect(settings.db_path)
    status_filter = "active"
    rows = db.get_jobs(conn, status=status_filter)
    total = len(rows)
    if args.all:
        _print_table(rows, "", total)
        return 0
    filters = load_filters(args.filters)
    shown = apply_filters(rows, filters)
    _print_table(shown, args.filters, total)
    return 0


def cmd_new(args) -> int:
    settings = load_settings(args.settings)
    conn = db.connect(settings.db_path)
    rows = db.get_jobs(conn, status="active")
    total = len(rows)
    filters = load_filters(args.filters)
    # Override days with the CLI value.
    filters = Filters(**{**filters.__dict__, "posted_within_days": args.days})
    shown = apply_filters(rows, filters)
    _print_table(shown, args.filters, total)
    return 0


def cmd_companies(args) -> int:
    settings = load_settings(args.settings)
    registry = load_companies(args.companies)
    conn = db.connect(settings.db_path)
    counts = {(r["company_name"], r["ats"]): r for r in db.company_counts(conn)}
    print(f"{'company':<24}  {'ats':<10}  {'slug':<20}  active  total  last_seen")
    print("-" * 90)
    for c in registry.companies:
        row = counts.get((c.name, c.ats))
        active = row["active"] if row else 0
        total = row["total"] if row else 0
        last = (row["last_seen"] or "")[:19] if row else "—"
        print(f"{c.name:<24}  {c.ats:<10}  {c.key:<20}  {active:<6}  {total:<5}  {last}")
    for feed in registry.feeds:
        # simplify shows up per-company inside the DB, so aggregate ATS totals.
        cur = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active,
                   MAX(last_seen) AS last_seen
              FROM jobs WHERE ats=?
            """,
            (feed,),
        )
        r = cur.fetchone()
        active = r["active"] or 0 if r else 0
        total = r["total"] or 0 if r else 0
        last = (r["last_seen"] or "")[:19] if r and r["last_seen"] else "—"
        print(f"{'(feed) ' + feed:<24}  {feed:<10}  {'—':<20}  {active:<6}  {total:<5}  {last}")
    return 0


def cmd_check(args) -> int:
    reg = poller.load_plugins()
    loaded = reg.get(args.plugin)
    if loaded is None or not plugins.is_board(loaded):
        valid = ", ".join(b.key for b in reg.boards())
        print(f"error: unknown plug-in {args.plugin!r}. Valid: {valid}")
        return 2
    try:
        if getattr(loaded.plugin, "needs_target", True) is False:
            target = poller.feed_target(loaded, load_settings(args.settings))
            label = loaded.key
        else:
            if not args.link:
                print(f"error: check {loaded.key} needs a link to one of its boards")
                return 2
            detect = getattr(loaded.plugin, "detect", None)
            target = detect(args.link) if callable(detect) else None
            if not isinstance(target, dict) or not target.get("key"):
                print(f"error: {loaded.key} found no board in that link")
                return 1
            label = f"{loaded.key}/{target['key']}"
        jobs = loaded.plugin.fetch(target)
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}")
        return 1
    print(f"{label}: {len(jobs)} jobs")
    for j in jobs[:5]:
        print(f"  - {j.title}  ({j.location or 'no-location'})")
    return 0


def cmd_export(args) -> int:
    settings = load_settings(args.settings)
    conn = db.connect(settings.db_path)
    reg = poller.load_plugins()

    rows = db.get_jobs(conn, status="all" if args.all else "active")
    total = len(rows)
    if not args.all:
        filters = load_filters(args.filters)
        rows = apply_filters(rows, filters)

    packets = []
    enriched = 0
    for row in rows:
        try:
            raw = json.loads(row["raw"] or "{}")
        except (ValueError, TypeError):
            raw = {}
        description = raw.get("description") or ""
        loaded = reg.get(row["ats"])
        job_text = getattr(loaded.plugin, "job_text", None) if loaded else None
        if not description and callable(job_text):
            job = plugins.stored_job(row)
            try:
                # None: the plug-in has the text to fetch (Workday), and a fetch is what
                # export is for. A text it already has is not exported (as before).
                needs_fetch = job_text(job, None, offline=True) is None
            except Exception:  # noqa: BLE001
                needs_fetch = False
            company = find_target(args.companies, row["ats"], row["company"]) if needs_fetch else None
            if company:
                try:
                    description = job_text(job, company, offline=False) or ""
                except Exception as exc:  # noqa: BLE001
                    logging.getLogger(__name__).warning(
                        "export: description fetch failed for %s/%s: %s",
                        row["company"],
                        row["job_id"],
                        exc,
                    )
                    description = ""
                if description:
                    raw["description"] = description
                    db.update_raw(
                        conn,
                        row["ats"],
                        row["company"],
                        row["job_id"],
                        json.dumps(raw),
                    )
                    enriched += 1
        packets.append(
            {
                "ats": row["ats"],
                "company": row["company"],
                "company_name": row["company_name"],
                "job_id": row["job_id"],
                "title": row["title"],
                "location": row["location"],
                "url": row["url"],
                "posted_at": row["posted_at"],
                "first_seen": row["first_seen"],
                "last_seen": row["last_seen"],
                "status": row["status"],
                "description": description,
            }
        )

    payload = json.dumps(packets, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
        print(
            f"Exported {len(packets)} of {total} jobs to {args.out} "
            f"({enriched} descriptions fetched)"
        )
    else:
        print(payload)
    return 0


def _slug_to_name(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title() or slug


def _entry(ats: str, target: dict) -> str:
    """One companies.yml line for a discovered board: its fields, then name and ats."""
    fields = [f"{k}: {v}" for k, v in target.items() if k not in ("key", "name")]
    return "{" + ", ".join([*fields, f"name: {_slug_to_name(target['key'])}", f"ats: {ats}"]) + "}"


def _write_discovered(path: Path, verified, failed, scanned: int, order) -> None:
    """Write a ready-to-paste discovered.yml. Verified entries are live YAML;
    failed candidates are commented out. `verified` holds (ats, target, count) and
    `failed` holds (ats, target, error)."""
    today = date.today().isoformat()
    lines = [
        "# Discovered boards — generated by `jobarr feed discover`.",
        f"# Generated {today}. Scanned {scanned} stored jobs.",
        "#",
        "# Review and paste the entries you want into config/companies.yml.",
        "# Nothing here is added automatically; boards already in companies.yml were skipped.",
        "# Verified boards are ready to paste; failed candidates are commented out below.",
        "",
        "companies:",
    ]
    if verified:
        for ats in order:
            group = sorted(
                ((t, c) for a, t, c in verified if a == ats),
                key=lambda t: t[0]["key"].lower(),
            )
            if not group:
                continue
            lines.append(f"  # {ats}")
            for target, count in group:
                lines.append(f"  - {_entry(ats, target)}   # {count} jobs, verified {today}")
    else:
        lines.append("  []")

    if failed:
        lines.append("")
        lines.append("# --- failed verification (the board may be wrong or gone) ---")
        for ats in order:
            group = sorted(
                ((t, e) for a, t, e in failed if a == ats),
                key=lambda t: t[0]["key"].lower(),
            )
            if not group:
                continue
            lines.append(f"#   {ats}")
            for target, err in group:
                lines.append(f"#   - {_entry(ats, target)}   # {err}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_discover(args) -> int:
    settings = load_settings(args.settings)
    registry = load_companies(args.companies)
    conn = db.connect(settings.db_path)
    reg = poller.load_plugins()
    boards = reg.boards()
    rows = db.get_jobs(conn, status="all")
    existing = {(c.ats, c.key.lower()) for c in registry.companies if c.key}
    candidates = discover.pick_new(discover.scan_rows(rows, boards), existing)

    print(
        f"Scanned {len(rows)} stored jobs; "
        f"found {len(candidates)} new candidate slug(s) to verify.",
        flush=True,
    )
    if not candidates:
        print("Nothing new to verify.")
        return 0

    is_tty = sys.stdout.isatty()
    verified: list[tuple[str, dict, int]] = []
    failed: list[tuple[str, dict, str]] = []
    n = len(candidates)
    width = len(str(n))
    for i, (ats, found) in enumerate(candidates, 1):
        slug = found["key"]
        target = {**found, "name": _slug_to_name(slug)}
        if i > 1:
            time.sleep(0.5)  # be polite between live fetches
        counter = f"[{i:>{width}}/{n}]"
        if is_tty:
            sys.stdout.write(f"\r  {counter} {ats}/{slug} …\033[K")
            sys.stdout.flush()
        try:
            # one page is enough to prove a board exists (a board that pages honours the key)
            jobs = reg.get(ats).plugin.fetch({**target, "first_page_only": True})
            verified.append((ats, target, len(jobs)))
        except Exception as exc:  # noqa: BLE001
            failed.append((ats, target, str(exc)))
            # Surface failures live (persist the line); keep successes to the summary.
            if is_tty:
                sys.stdout.write(f"\r  ✗ {ats}/{slug}: {exc}\033[K\n")
            else:
                print(f"  ✗ {ats}/{slug}: {exc}", flush=True)
        if not is_tty and (i % 25 == 0 or i == n):
            print(
                f"  …{i}/{n} checked ({len(verified)} ok, {len(failed)} failed)",
                flush=True,
            )
    if is_tty:
        sys.stdout.write("\r\033[K")
        sys.stdout.flush()

    order = [b.key for b in boards]
    out_path = Path(args.companies).parent / "discovered.yml"
    _write_discovered(out_path, verified, failed, len(rows), order)

    print(f"\nVerified {len(verified)} board(s); {len(failed)} failed.")
    for ats in order:
        v = sum(1 for a, _, _ in verified if a == ats)
        f = sum(1 for a, _, _ in failed if a == ats)
        if v or f:
            print(f"  {ats}: {v} verified, {f} failed")
    print(
        f"Wrote {len(verified)} ready-to-paste entries "
        f"(+{len(failed)} commented) to {out_path}"
    )
    return 0


def cmd_stats(args) -> int:
    settings = load_settings(args.settings)
    conn = db.connect(settings.db_path)
    s = db.stats(conn)
    print(f"total:      {s['total']}")
    print(f"active:     {s['active']}")
    print(f"closed:     {s['closed']}")
    print(f"unnotified: {s['unnotified']}")
    print()
    print(f"{'company':<24}  {'ats':<10}  active  closed  total")
    for row in db.company_counts(conn):
        print(
            f"{_truncate(row['company_name'], 24):<24}  "
            f"{row['ats']:<10}  "
            f"{row['active'] or 0:<6}  "
            f"{row['closed'] or 0:<6}  "
            f"{row['total']}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jobarr feed", description="Local job posting monitor")
    p.add_argument("--companies", default=DEFAULT_COMPANIES)
    p.add_argument("--filters", default=DEFAULT_FILTERS)
    p.add_argument("--settings", default=DEFAULT_SETTINGS)
    p.add_argument("-v", "--verbose", action="store_true")

    sub = p.add_subparsers(dest="command", required=True)

    p_poll = sub.add_parser("poll", help="fetch all sources, upsert, mark closed, notify")
    p_poll.add_argument(
        "--seed",
        action="store_true",
        help="after polling, mark every job not yet announced as announced "
        "and post nothing (use once after changing a feed URL)",
    )

    p_list = sub.add_parser("list", help="print filtered active jobs")
    p_list.add_argument("--all", action="store_true", help="ignore filters")

    p_new = sub.add_parser("new", help="jobs first_seen in the last N days")
    p_new.add_argument("--days", type=int, default=2)

    sub.add_parser("companies", help="list registry + last poll result per company")

    p_check = sub.add_parser("check", help="one-off fetch: print count + 5 sample titles")
    p_check.add_argument("plugin", help="a board plug-in key, e.g. greenhouse")
    p_check.add_argument(
        "link", nargs="?", default="",
        help="a link to one of the board's pages (a feed such as simplify needs none)",
    )

    sub.add_parser(
        "discover",
        help="scan stored jobs for boards the plug-ins know, verify, "
        "and write config/discovered.yml",
    )

    p_export = sub.add_parser(
        "export", help="export jobs as JSON (lazily fetches workday descriptions)"
    )
    p_export.add_argument("--all", action="store_true", help="ignore filters; include closed")
    p_export.add_argument("--out", help="write JSON to this file instead of stdout")

    sub.add_parser("stats", help="totals by company/status")
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    dispatch = {
        "poll": cmd_poll,
        "list": cmd_list,
        "new": cmd_new,
        "companies": cmd_companies,
        "check": cmd_check,
        "discover": cmd_discover,
        "export": cmd_export,
        "stats": cmd_stats,
    }
    try:
        return dispatch[args.command](args)
    except FilterConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
