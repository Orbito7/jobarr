"""JSON API under /api/ — the presentation layer for the React SPA.

Every endpoint here preserves the exact behavior, write rules, and safety
guarantees of the original server-rendered routes. The only additions are:

* rows are serialized to JSON (minus the heavy `raw` blob) and annotated with
  read-only heuristic badges (see `badges.py`), and
* a new *display-only* `hide_red` toggle that drops red-flagged rows.

No write path, filter decision, logging, or safety guarantee changed.
"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, current_app, jsonify, request

from jobarr.feed.filters import Filters, apply as apply_filters, load_filters

from . import autopilot, badges as badges_mod, plugins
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


def _latest_runs(cfg: Config) -> dict:
    """runs.latest_by_job, or {} when jobhub.db is missing or unreadable so the
    jobs list never breaks over run annotations."""
    import os.path

    if not os.path.isfile(cfg.runs.runs_db):
        return {}
    try:
        conn = runs_mod.connect(cfg.runs.runs_db)
        try:
            return runs_mod.latest_by_job(conn)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - annotation is best-effort
        return {}


# A starred job leaves Saved once it has one of these; failed/skipped/canceled
# runs put it back (it's waiting on the user again).
_SAVED_HIDING = ("queued", "running", "done")


def _registry():
    reg = current_app.config.get("ADAPTERS")
    return reg if reg is not None else plugins.current()


def _job_out(r: Any, b: Any, latest: dict, auto: dict, reg) -> dict:
    """A jobs-list row: the job, its badges, latest run and JD availability. A job whose
    source is a loaded extension source also carries the plug-in's `ref` and ISO `deadline`, and its
    autopilot status (`autoapply`); `posting_id` (= job_id) stays until the screens move."""
    d = _row_to_dict(r)
    d["badges"] = b.as_dict()
    run = latest.get((r["ats"], r["company"], r["job_id"]))
    d["run"] = (
        {"id": run["id"], "status": run["status"], "fit": run["fit"]} if run else None
    )
    d["has_description"] = has_description(r)
    d["source"] = r["ats"]
    loaded = reg.get(r["ats"])
    described = plugins.describe(loaded, r)
    d["ref"], d["deadline"] = described["ref"], described["deadline"]
    owned = loaded is not None and plugins.is_extension(loaded)
    d["posting_id"] = r["job_id"] if owned else None
    d["autoapply"] = auto.get(r["ats"], {}).get(r["job_id"]) if owned else None
    return d


def _autoapply_statuses(cfg: Config, reg) -> dict:
    """{source: {job_id: autopilot status}} for each loaded adapter, or {} when the runs DB
    is missing or unreadable."""
    import os.path

    keys = [x.key for x in reg.extension_sources()]
    if not keys or not os.path.isfile(cfg.runs.runs_db):
        return {}
    try:
        conn = runs_mod.connect(cfg.runs.runs_db)
        try:
            return {k: autopilot.statuses(conn, k) for k in keys}
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - annotation is best-effort
        return {}


def _saved_rows(cfg: Config, conn: Any) -> list[dict]:
    """Starred jobs with no queued/running/done run; needs-description first."""
    latest = _latest_runs(cfg)
    fy = load_filters(cfg.filters_path)
    reg = _registry()
    auto = _autoapply_statuses(cfg, reg)
    out = []
    for r in db.get_interested_jobs(conn):
        run = latest.get((r["ats"], r["company"], r["job_id"]))
        if run and run["status"] in _SAVED_HIDING:
            continue
        d = _job_out(r, badges_mod.compute(r, fy), latest, auto, reg)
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


def _sources(cfg: Config) -> dict:
    """/api/config's view of the loaded plug-ins: each extension source's key, label, hints and
    whether it autopilots; `autopilot` when any loaded one does; and why any plug-in didn't load."""
    reg = _registry()
    off = plugins.disabled(cfg)
    plugin_list = [{"key": a.key, "label": a.label, "builtin": a.builtin,
                    "enabled": a.key not in off,
                    "abilities": [n for n, fn in (("board", plugins.is_board),
                                                  ("extension", plugins.is_extension),
                                                  ("apply", plugins.is_apply)) if fn(a)]}
                   for a in reg.all()]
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
            src = request.args.get("src", "all")
            if src not in ("all", "boards") and src not in owned:
                src = "all"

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
            total = len(base_rows)
            rows = base_rows

            # filters.yml is loaded once: used both for the optional filter pass
            # and (always) for badge annotation.
            fy_badges = load_filters(cfg.filters_path)

            if src == "boards":
                rows = [r for r in rows if r["ats"] not in owned]
            elif src != "all":
                rows = [r for r in rows if r["ats"] == src]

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
            latest = _latest_runs(cfg)
            auto = _autoapply_statuses(cfg, reg)
            for r in rows:
                b = badges_mod.compute(r, fy_badges)
                if b.red_flags:
                    red_count += 1
                    if hide_red:
                        continue
                out.append(_job_out(r, b, latest, auto, reg))

            companies = db.distinct_company_names(conn)
        finally:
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
                "us_selected": us_selected,
                "us_all": us_all,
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
