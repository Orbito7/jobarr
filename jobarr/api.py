"""JSON API under /api/ — the presentation layer for the React SPA.

Every endpoint here preserves the exact behavior, write rules, and safety
guarantees of the original server-rendered routes. The only additions are:

* rows are serialized to JSON (minus the heavy `raw` blob) and annotated with
  read-only heuristic badges (see `badges.py`), and
* a new *display-only* `hide_red` toggle that drops red-flagged rows.

No write path, filter decision, logging, or safety guarantee changed.
"""

from __future__ import annotations

import contextlib
import copy
import os
from typing import Any, Optional

from flask import Blueprint, current_app, jsonify, request

from jobarr.feed.filters import Filters, apply as apply_filters, load_filters as _load_filters

from . import autopilot, badges as badges_mod, boards as boards_mod, feedlink, plugins
from . import applications as apps_mod, db, intake as intake_mod, profile as profile_mod, runs as runs_mod
from .api_settings import feed_enabled
from .config import Config
from .jd import extract_jd, has_description
from .logutil import log_action
from .jobstatus import set_job_status  # noqa: F401 - re-exported; tests import it from here

WITHIN_CHOICES = {"1": 1, "3": 3, "7": 7, "30": 30, "all": 0}

# Fields exposed to the client. `raw` (the full ATS payload) is deliberately
# omitted — it is large and only needed server-side for JD extraction.
_ROW_FIELDS = (
    "ats", "company", "company_name", "job_id", "title", "location", "url",
    "posted_at", "first_seen", "last_seen", "status", "user_status",
)


def _row_to_dict(row: Any) -> dict:
    d = {k: (row[k] if k in row.keys() else None) for k in _ROW_FIELDS}
    # first_seen is an ISO timestamp; the table shows the date portion.
    return d


_FILTERS_CACHE: dict = {}


def load_filters(path):  # noqa: F811 - cached by mtime; callers get their own copy to edit
    """filters.yml, read again only when the file changed (the Jobs list asks on every poll)."""
    try:
        st = os.stat(path)
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return _load_filters(path)
    hit = _FILTERS_CACHE.get(str(path))
    if hit is None or hit[0] != stamp:
        hit = (stamp, _load_filters(path))  # a bad file raises and is not cached
        _FILTERS_CACHE[str(path)] = hit
    return copy.deepcopy(hit[1])


@contextlib.contextmanager
def _runs_conn(cfg: Config, conn: Any = None):
    """The runs DB connection a request already has, or a new one (None when the file is
    missing or unreadable). Only a connection opened here is closed here."""
    if conn is not None:
        yield conn
        return
    if not os.path.isfile(cfg.runs.runs_db):
        yield None
        return
    try:
        own = runs_mod.connect(cfg.runs.runs_db)
    except Exception:  # noqa: BLE001 - annotation is best-effort
        yield None
        return
    try:
        yield own
    finally:
        own.close()


def _latest_runs(cfg: Config, conn: Any = None) -> dict:
    """runs.latest_by_job, or {} when jobhub.db is missing or unreadable so the
    jobs list never breaks over run annotations."""
    try:
        with _runs_conn(cfg, conn) as rc:
            return feedlink.fold_latest(rc, runs_mod.latest_by_job(rc)) if rc is not None else {}
    except Exception:  # noqa: BLE001 - annotation is best-effort
        return {}


# A starred job leaves Saved once it has one of these; failed/skipped/canceled
# runs put it back (it's waiting on the user again).
_SAVED_HIDING = ("queued", "running", "done")


def _registry():
    reg = current_app.config.get("ADAPTERS")
    return reg if reg is not None else plugins.current()


def _board_info(r: Any, loaded: Any, link: Optional[str], reg) -> tuple[str, bool]:
    """(board, autopilot_ready) for a row. The board comes from the job url, else the apply
    link; ready means that board's plug-in in the registry takes autopilot."""
    url = r["url"] if "url" in r.keys() else None
    board = boards_mod.board_for(r["ats"], url)
    if board == "other" and link:
        url = link
        board = boards_mod.board_for(r["ats"], link)
    entry = reg.get(board) if board in boards_mod.AUTOPILOT_BOARDS else None
    ready = entry is not None and plugins.is_apply(entry)
    if ready and r["ats"] != board:
        # a feed job: autopilot links it to the board's own job, so the link must name one
        ready = feedlink.target_for(url) is not None
    return board, ready


def _feed_links(cfg: Config, conn: Any = None) -> dict:
    """{feed job key: board job key} for each active feed link, or {} when the runs DB is
    missing or unreadable."""
    try:
        with _runs_conn(cfg, conn) as rc:
            if rc is None:
                return {}
            feedlink.ensure_table(rc)
            rows = rc.execute("SELECT * FROM feed_links WHERE undone_at IS NULL").fetchall()
    except Exception:  # noqa: BLE001 - annotation is best-effort
        return {}
    return dict(feedlink.keys_of(dict(x)) for x in rows)


def _job_out(r: Any, b: Any, latest: dict, auto: dict, reg, steps: Optional[dict] = None,
             links: Optional[dict] = None) -> dict:
    """A jobs-list row: the job, its badges, latest run and JD availability. A job whose
    source is a loaded extension source also carries the plug-in's `ref` and ISO `deadline`, and its
    autopilot status (`autoapply`); `posting_id` (= job_id) stays until the screens move."""
    steps = steps or {}
    d = _row_to_dict(r)
    d["badges"] = b.as_dict()
    run = latest.get((r["ats"], r["company"], r["job_id"]))
    d["run"] = (
        {"id": run["id"], "status": run["status"], "fit": run["fit"]} if run else None
    )
    d["has_description"] = has_description(r)
    d["source"] = r["ats"]
    loaded = reg.get(r["ats"])
    link = plugins.apply_url(loaded, r)
    d["apply_url"] = link if link and link != d.get("url") else None
    d["board"], d["autopilot_ready"] = _board_info(r, loaded, link, reg)
    described = plugins.describe(loaded, r)
    d["ref"], d["deadline"] = described["ref"], described["deadline"]
    owned = loaded is not None and plugins.is_extension(loaded)
    d["posting_id"] = r["job_id"] if owned else None
    d["autoapply"] = auto.get(r["ats"], {}).get(r["job_id"]) if owned else None
    d["autoapply_step"] = steps.get(r["ats"], {}).get(r["job_id"]) if owned else None
    native = (links or {}).get((r["ats"], r["company"], r["job_id"]))
    if native is not None and not owned:
        # a feed job sent to autopilot: its status lives on the board's job
        d["autoapply"] = auto.get(native[0], {}).get(native[2])
        d["autoapply_step"] = steps.get(native[0], {}).get(native[2])
    return d


def _autoapply_statuses(cfg: Config, reg, conn: Any = None) -> tuple[dict, dict]:
    """({source: {job_id: autopilot status}}, {source: {job_id: held step}}) for each loaded
    adapter, or ({}, {}) when the runs DB is missing or unreadable."""
    keys = [x.key for x in reg.extension_sources()]
    if not keys:
        return {}, {}
    try:
        with _runs_conn(cfg, conn) as rc:
            if rc is None:
                return {}, {}
            rows = {k: autopilot.rows_for(rc, k) for k in keys}
    except Exception:  # noqa: BLE001 - annotation is best-effort
        return {}, {}
    return ({k: {j: r["status"] for j, r in v.items()} for k, v in rows.items()},
            {k: {j: r["held_step"] for j, r in v.items()} for k, v in rows.items()})


def _saved_rows(cfg: Config, conn: Any) -> list[dict]:
    """Starred jobs with no queued/running/done run; needs-description first."""
    fy = load_filters(cfg.filters_path)
    reg = _registry()
    with _runs_conn(cfg) as rc:  # one connection for the three annotations
        latest = _latest_runs(cfg, rc)
        auto, steps = _autoapply_statuses(cfg, reg, rc)
        links = _feed_links(cfg, rc)
    out = []
    twins = set(links.values())
    for r in db.get_interested_jobs(conn):
        if (r["ats"], r["company"], r["job_id"]) in twins:
            continue
        run = latest.get((r["ats"], r["company"], r["job_id"]))
        if run and run["status"] in _SAVED_HIDING:
            continue
        d = _job_out(r, badges_mod.compute(r, fy), latest, auto, reg, steps, links)
        d["needs_description"] = d["has_description"] is False
        out.append(d)
    out.sort(key=lambda d: not d["needs_description"])  # stable: keeps newest-first
    return out


def _active_run_count(cfg: Config) -> int:
    import os.path

    if not os.path.isfile(cfg.runs.runs_db):
        return 0
    conn = runs_mod.connect(cfg.runs.runs_db)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM runs WHERE status IN ('queued','running')"
        ).fetchone()[0]
    finally:
        conn.close()


def plugin_entries(cfg: Config, reg=None) -> list[dict]:
    """Each loaded plug-in as the Settings page shows it, with its setup `issues`."""
    reg = reg if reg is not None else _registry()
    off = plugins.disabled(cfg)
    return [{"key": a.key, "label": a.label, "builtin": a.builtin,
             "enabled": a.key not in off,
             "abilities": [n for n, fn in (("board", plugins.is_board),
                                           ("extension", plugins.is_extension),
                                           ("apply", plugins.is_apply)) if fn(a)],
             "issues": plugins.setup_issues(a, cfg)}
            for a in reg.all()]


def _sources(cfg: Config) -> dict:
    """/api/config's view of the loaded plug-ins: each extension source's key, label, hints and
    whether it autopilots; `autopilot` when any loaded one does; and why any plug-in didn't load."""
    reg = _registry()
    plugin_list = plugin_entries(cfg, reg)
    sources = [{"key": a.key, "label": a.label,
                "hints": dict(plugins.attr(a, "hints", None) or {}),
                "autopilot": plugins.is_apply(a)} for a in reg.extension_sources()]
    return {"plugins": plugin_list, "sources": sources, "autopilot": any(s["autopilot"] for s in sources),
            "plugin_errors": [{"name": e["name"], "reason": e["reason"]} for e in reg.errors]}


def create_api(cfg: Config) -> Blueprint:
    bp = Blueprint("api", __name__, url_prefix="/api")

    # -------------------------------------------------------------- config
    @bp.get("/config")
    def config():
        """Static UI metadata so the frontend hardcodes nothing."""
        import os.path

        conn = runs_mod.connect(cfg.runs.runs_db)
        try:
            feed_on = feed_enabled(cfg, conn)
            profile_ok = profile_mod.is_complete(profile_mod.get(conn))
        finally:
            conn.close()
        return jsonify({
            "location_chips": cfg.jobs_page.location_chips,
            "within_choices": ["1", "3", "7", "30", "all"],
            "user_status_values": cfg.jobs_page.user_status_values,
            "jobs_defaults": {
                "status": cfg.jobs_page.default_status,
                "user_status": list(cfg.jobs_page.default_user_status),
                "within": str(cfg.jobs_page.default_within_days),
                "use_filters": cfg.jobs_page.default_use_filters_yml,
            },
            "tracker": {"status_values": cfg.tracker.status_values},
            "repo_launch": cfg.repo_launch,
            "filters_yml_present": os.path.isfile(cfg.filters_path),
            "feed_enabled": feed_on,
            "profile_complete": profile_ok,
            "footer_image": profile_mod.footer_path(cfg).is_file(),
            **_sources(cfg),
        })

    # ---------------------------------------------------------------- jobs
    @bp.get("/jobs")
    def jobs():
        conn = db.read_conn(cfg.db_path)
        stack = contextlib.ExitStack()
        try:
            # --- read UI filter state (identical to the original route) ---
            status = request.args.get("status", cfg.jobs_page.default_status)
            if status not in ("active", "closed", "all"):
                status = "active"
            q = (request.args.get("q") or "").strip()
            loc = (request.args.get("loc") or "").strip()
            company = (request.args.get("company") or "").strip()
            within_key = request.args.get("within", str(cfg.jobs_page.default_within_days))
            within_days = WITHIN_CHOICES.get(within_key, cfg.jobs_page.default_within_days)

            if "use_filters" in request.args:
                use_filters = request.args.get("use_filters") == "1"
            else:
                use_filters = cfg.jobs_page.default_use_filters_yml

            hide_red = request.args.get("hide_red") == "1"

            reg = _registry()
            owned = {x.key for x in reg.extension_sources()}  # sources the extension brings in
            board_raw = request.args.getlist("board")
            board_selected = list(dict.fromkeys(v for v in board_raw if v in boards_mod.BOARDS))
            if not board_selected or "all" in board_raw:
                board_selected = ["all"]
            board_all = board_selected == ["all"]
            ready = request.args.get("ready") == "1"
            src_raw = request.args.getlist("src")
            if not src_raw or "all" in src_raw:
                src_selected = ["all"]
            else:
                src_selected = list(dict.fromkeys(
                    v for v in src_raw if v == "boards" or v in owned
                ))
                if not src_selected:
                    src_selected = ["all"]
            src_all = src_selected == ["all"]
            src = src_selected[0] if len(src_selected) == 1 else ",".join(src_selected)

            if "us" in request.args:
                us_selected = request.args.getlist("us")
            else:
                us_selected = list(cfg.jobs_page.default_user_status)
            us_all = "all" in us_selected or not us_selected
            us_set = None if us_all else {"" if v == "untouched" else v for v in us_selected}

            # --- base rows (status filter) ---
            base_status = None if status == "all" else status
            base_rows = db.get_jobs(conn, status=base_status)
            # an off plug-in's jobs leave this list (Runs, Home and the Tracker keep them)
            off = plugins.disabled(cfg)
            if off:
                base_rows = [r for r in base_rows if r["ats"] not in off]
            # the board's copy of a feed job sent to autopilot shows as the feed job
            rc = stack.enter_context(_runs_conn(cfg))  # one runs connection for the request
            links = _feed_links(cfg, rc)
            twins = set(links.values())
            base_rows = [r for r in base_rows if (r["ats"], r["company"], r["job_id"]) not in twins]
            total = len(base_rows)
            rows = base_rows

            # filters.yml is loaded once: used both for the optional filter pass
            # and (always) for badge annotation.
            fy_badges = load_filters(cfg.filters_path)

            if not src_all:
                want_boards = "boards" in src_selected
                want_keys = {v for v in src_selected if v != "boards"}
                # a built-in board stays under "boards" even when a companion also takes its jobs
                not_boards = {k for k in owned if not plugins.is_board(reg.get(k))}
                rows = [
                    r for r in rows
                    if r["ats"] in want_keys or (want_boards and r["ats"] not in not_boards)
                ]

            if not board_all or ready:
                kept_rows = []
                for r in rows:
                    loaded = reg.get(r["ats"])
                    board, ok = _board_info(r, loaded, plugins.apply_url(loaded, r), reg)
                    if (board_all or board in board_selected) and (ok or not ready):
                        kept_rows.append(r)
                rows = kept_rows

            if use_filters:
                fy = load_filters(cfg.filters_path)
                fy.status = "all"
                fy.posted_within_days = 0
                # An adapter's rows skip filters.yml unless it has `uses_filters`: the user
                # usually filtered them already on the site they came from.
                skip = {k for k in owned if not plugins.uses_filters(reg.get(k))}
                kept = {id(r) for r in apply_filters(
                    [r for r in rows if r["ats"] not in skip], fy)}
                rows = [r for r in rows if r["ats"] in skip or id(r) in kept]

            ui = Filters(
                status="all",
                posted_within_days=within_days,
                include_title=[q] if q else [],
                include_location=[loc] if loc else [],
            )
            rows = apply_filters(rows, ui)

            if company:
                rows = [r for r in rows if r["company_name"] == company]
            if us_set is not None:
                rows = [r for r in rows if (r["user_status"] or "") in us_set]

            # --- annotate with badges (read-only) + optional hide_red ---
            out = []
            red_count = 0
            latest = _latest_runs(cfg, rc)
            auto, steps = _autoapply_statuses(cfg, reg, rc)
            for r in rows:
                b = badges_mod.compute(r, fy_badges)
                if b.red_flags:
                    red_count += 1
                    if hide_red:
                        continue
                out.append(_job_out(r, b, latest, auto, reg, steps, links))

            companies = db.distinct_company_names(conn)
        finally:
            stack.close()
            conn.close()

        return jsonify({
            "rows": out,
            "shown": len(out),
            "total": total,
            "red_flagged": red_count,
            "companies": companies,
            "state": {
                "status": status,
                "q": q,
                "loc": loc,
                "company": company,
                "within": within_key,
                "use_filters": use_filters,
                "hide_red": hide_red,
                "src": src,
                "src_selected": src_selected,
                "src_all": src_all,
                "us_selected": us_selected,
                "us_all": us_all,
                "board_selected": board_selected,
                "board_all": board_all,
                "ready": ready,
            },
        })

    @bp.get("/saved")
    def saved():
        conn = db.read_conn(cfg.db_path)
        try:
            return jsonify({"rows": _saved_rows(cfg, conn)})
        finally:
            conn.close()

    @bp.get("/counts")
    def counts():
        conn = db.read_conn(cfg.db_path)
        try:
            n_saved = len(_saved_rows(cfg, conn))
        finally:
            conn.close()
        return jsonify({"saved": n_saved, "runs_active": _active_run_count(cfg)})

    @bp.post("/jobs/status")
    def job_status():
        data = request.get_json(silent=True) or {}
        ats = data.get("ats", "")
        company = data.get("company", "")
        job_id = data.get("job_id", "")
        value = data.get("value", "")
        try:
            previous = set_job_status(cfg, ats, company, job_id, value)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "user_status": value, "previous": previous})

    # -------------------------------------------------------------- tailor
    @bp.post("/tailor")
    def tailor():
        data = request.get_json(silent=True) or {}
        ats = data.get("ats", "")
        company = data.get("company", "")
        job_id = data.get("job_id", "")

        conn = db.read_conn(cfg.db_path)
        try:
            row = db.get_job(conn, ats, company, job_id)
        finally:
            conn.close()
        if row is None:
            return jsonify({"ok": False, "error": "Job not found."}), 404

        extracted = extract_jd(row, cfg)
        result = intake_mod.create_intake(
            cfg,
            company=row["company_name"],
            title=row["title"],
            url=row["url"],
            jd_text=extracted.text,
            source=extracted.source,
            needs_paste=extracted.needs_paste,
        )

        # Nudge status to interested if untouched.
        db.set_user_status_if_untouched(cfg.db_path, ats, company, job_id, "interested")

        warning = None
        if extracted.needs_paste:
            warning = (
                "No job description was available for this posting (e.g. a "
                "Simplify listing). A placeholder was written — open the link, "
                "copy the JD into the file, then run the command below."
            )
        return jsonify({
            "ok": True,
            "result": _intake_result(result),
            "job_url": row["url"],
            "source": extracted.source,
            "warning": warning,
        })

    # -------------------------------------------------------------- intake
    @bp.post("/intake")
    def intake():
        data = request.get_json(silent=True) or {}
        company = (data.get("company") or "").strip()
        title = (data.get("title") or "").strip()
        url = (data.get("url") or "").strip()
        description = (data.get("description") or "").strip()
        if not company or not title:
            return jsonify({
                "ok": False,
                "error": "Company and role title are required.",
                "fields": {
                    "company": not company,
                    "title": not title,
                },
            }), 400
        needs_paste = not description
        from .jd import PLACEHOLDER

        result = intake_mod.create_intake(
            cfg,
            company=company,
            title=title,
            url=url,
            jd_text=description or PLACEHOLDER,
            source="manual",
            needs_paste=needs_paste,
        )
        warning = None
        if needs_paste:
            warning = "No JD text was pasted — a placeholder was written."
        return jsonify({
            "ok": True,
            "result": _intake_result(result),
            "job_url": url,
            "warning": warning,
        })

    return bp


def _intake_result(result) -> dict:
    return {
        "path": result.path,
        "slug": result.slug,
        "relpath": result.relpath,
        "needs_paste": result.needs_paste,
    }
