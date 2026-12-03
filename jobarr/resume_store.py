"""The master resume in jobhub.db: append-only versions, the live pointer (a settings key),
drafts, and the Approve / Undo compare-and-swaps. Artifacts (PDF, page images) live under
resume_dir(cfg)/{versions,drafts}/<id>/. Stdlib only: the worker imports it."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Optional

from . import profile, settings
from .resume_tex import has_blocks, normalize, sha
from .runs import _now

TEMPLATE_SOURCE = "template"
LIVE_KEY = "resume_live_version_id"
SOURCES = ("import", "dev", "layout", "editor", "claude", "undo", "blocks", "template")
OPEN = ("drafting", "checking", "ready", "failed")
STALE = "The resume changed since this draft. Redraft."
_DRAFT_FIELDS = {"status", "content", "check_json", "checked_sha", "summary_json", "error",
                 "retry_after", "details_json"}


class Conflict(Exception):
    """A compare-and-swap lost, or the action doesn't apply. The message is shown as-is."""


def resume_dir(cfg) -> Path:
    return Path(cfg.runs.resume_dir) if cfg.runs.resume_dir else Path(cfg.runs.runs_dir).parent / "resume"


def artifact_dir(root: Path, kind: str, ident: int) -> Path:
    if kind not in ("drafts", "versions"):
        raise ValueError(kind)
    return Path(root) / kind / str(int(ident))


def _row(r) -> Optional[dict]:
    return dict(r) if r is not None else None


def live_id(conn: sqlite3.Connection) -> Optional[int]:
    v = settings.get_value(conn, LIVE_KEY)
    return int(v) if v else None


def get_version(conn: sqlite3.Connection, vid: int) -> Optional[dict]:
    return _row(conn.execute("SELECT * FROM resume_versions WHERE id=?", (vid,)).fetchone())


def live(conn: sqlite3.Connection) -> Optional[dict]:
    vid = live_id(conn)
    return get_version(conn, vid) if vid is not None else None


UNDO_STOPS = "Undo stops at the one-time resume update."


def can_undo(version: dict, conn: Optional[sqlite3.Connection] = None) -> bool:
    """With `conn`, also false when going back would lose the header and footer blocks."""
    if version["parent_id"] is None or version["source"] == "blocks":
        return False
    if conn is not None:
        parent = get_version(conn, version["parent_id"])
        if parent is not None and has_blocks(version["content"]) and not has_blocks(parent["content"]):
            return False
    return True


def is_template(version: Optional[dict]) -> bool:
    """True when there is no version yet, or the live one is still the shipped template."""
    return version is None or version["source"] == TEMPLATE_SOURCE


def _begin(conn) -> None:
    settings.ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")


def _insert_version(conn, content: str, source: str, note: str, parent_id: Optional[int]) -> int:
    if source not in SOURCES:
        raise ValueError(f"bad source {source!r}")
    content = normalize(content)
    cur = conn.execute(
        "INSERT INTO resume_versions (content, sha256, parent_id, source, note, created_at)"
        " VALUES (?,?,?,?,?,?)", (content, sha(content), parent_id, source, note, _now()))
    vid = cur.lastrowid
    settings.set_value(conn, LIVE_KEY, str(vid))
    return vid


def add_version(conn: sqlite3.Connection, content: str, *, source: str, note: str,
                expected_live: Optional[int], parent_id: Optional[int] = None) -> int:
    _begin(conn)
    try:
        if live_id(conn) != expected_live:
            raise Conflict(STALE)
        vid = _insert_version(conn, content, source, note,
                              parent_id if parent_id is not None else expected_live)
        conn.execute("COMMIT")
        return vid
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def seed_template(conn: sqlite3.Connection, template_tex: str) -> Optional[int]:
    """Add the shipped template as the first, live version when no version exists. No gate:
    there is nothing of the person's to check yet. A second call does nothing."""
    _begin(conn)
    try:
        if live_id(conn) is not None or conn.execute(
                "SELECT 1 FROM resume_versions LIMIT 1").fetchone():
            conn.execute("ROLLBACK")
            return None
        vid = _insert_version(conn, template_tex, TEMPLATE_SOURCE, "Starting template", None)
        conn.execute("COMMIT")
        return vid
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def get_draft(conn: sqlite3.Connection, did: int) -> Optional[dict]:
    return _row(conn.execute("SELECT * FROM resume_drafts WHERE id=?", (did,)).fetchone())


def open_draft(conn: sqlite3.Connection) -> Optional[dict]:
    q = ",".join("?" * len(OPEN))
    return _row(conn.execute(f"SELECT * FROM resume_drafts WHERE status IN ({q})"
                             " ORDER BY id DESC LIMIT 1", OPEN).fetchone())


def create_draft(conn: sqlite3.Connection, *, mode: str, request: str, base_version_id: int,
                 content: Optional[str], fact_ids: Optional[list], layout_unlocked: bool,
                 replace: bool, hold: bool = False) -> int:
    """hold=True (import only) starts the draft as 'ready', a status the worker's picker and
    recover() ignore; the caller flips it to 'drafting' with set_draft once its source file is
    on disk, so the worker can never see an import draft without its source."""
    if mode not in ("claude", "hand", "import"):
        raise ValueError(f"bad mode {mode!r}")
    if content is not None:
        content = normalize(content)
    _begin(conn)
    try:
        q = ",".join("?" * len(OPEN))
        if conn.execute(f"SELECT 1 FROM resume_drafts WHERE status IN ({q})", OPEN).fetchone():
            if not replace:
                raise Conflict("A draft is already open.")
            conn.execute(f"UPDATE resume_drafts SET status='discarded', updated_at=?"
                         f" WHERE status IN ({q})", (_now(), *OPEN))
        now = _now()
        cur = conn.execute(
            "INSERT INTO resume_drafts (base_version_id, mode, request, fact_ids_json, content,"
            " sha256, layout_unlocked, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (base_version_id, mode, normalize(request or ""),
             json.dumps(fact_ids) if fact_ids else None, content,
             sha(content) if content is not None else None, 1 if layout_unlocked else 0,
             "ready" if hold else ("checking" if mode == "hand" else "drafting"), now, now))
        conn.execute("COMMIT")
        return cur.lastrowid
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def set_details(conn: sqlite3.Connection, did: int, details: Optional[dict]) -> None:
    """Store (or clear, with None) the details an import read from the resume."""
    conn.execute("UPDATE resume_drafts SET details_json=?, updated_at=? WHERE id=?",
                 (json.dumps(details, ensure_ascii=False) if details is not None else None,
                  _now(), did))


def set_draft(conn: sqlite3.Connection, did: int, *, expect_status: str, **fields) -> bool:
    """Update a draft only if it is still in expect_status (False = it moved on, e.g.
    discarded while Claude ran)."""
    bad = set(fields) - _DRAFT_FIELDS
    if bad:
        raise ValueError(f"unknown draft fields {sorted(bad)}")
    if "content" in fields and fields["content"] is not None:
        fields["content"] = normalize(fields["content"])
        fields["sha256"] = sha(fields["content"])
    fields["updated_at"] = _now()
    cols = ", ".join(f"{k}=?" for k in fields)
    cur = conn.execute(f"UPDATE resume_drafts SET {cols} WHERE id=? AND status=?",
                       (*fields.values(), did, expect_status))
    return cur.rowcount > 0


def discard(conn: sqlite3.Connection, did: int) -> bool:
    q = ",".join("?" * len(OPEN))
    cur = conn.execute(f"UPDATE resume_drafts SET status='discarded', updated_at=?"
                       f" WHERE id=? AND status IN ({q})", (_now(), did, *OPEN))
    return cur.rowcount > 0


def _copy_artifacts(src: Path, dest: Path) -> None:
    try:
        if src.is_dir():
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
    except OSError as e:
        print(f"resume: could not copy {src} to {dest}: {e}", file=sys.stderr, flush=True)


def _note_for(d: dict) -> str:
    try:
        title = json.loads(d.get("summary_json") or "{}").get("title")
    except (ValueError, AttributeError):
        title = None
    if isinstance(title, str) and title.strip():
        return title.strip()[:120]
    first = (d.get("request") or "").strip().split("\n", 1)[0].strip()
    return first[:80] if first else "Edited by hand"


def _approve_in_tx(conn: sqlite3.Connection, did: int) -> int:
    """The Approve checks and writes, inside the caller's BEGIN IMMEDIATE. No commit."""
    d = get_draft(conn, did)
    if d is None:
        raise Conflict("Draft not found.")
    if d["status"] != "ready":
        raise Conflict("This draft isn't ready to approve.")
    try:
        ok = json.loads(d["check_json"] or "{}").get("ok") is True
    except (ValueError, AttributeError):
        ok = False
    if not ok or not d["checked_sha"] or d["checked_sha"] != d["sha256"]:
        raise Conflict("This draft hasn't passed its checks.")
    if d["base_version_id"] != live_id(conn):
        raise Conflict(STALE)
    if d["layout_unlocked"]:
        source = "layout"
    elif d["mode"] == "import":
        source = "import"
    else:
        source = "claude" if d["mode"] == "claude" else "editor"
    vid = _insert_version(conn, d["content"], source, _note_for(d), d["base_version_id"])
    conn.execute("UPDATE resume_drafts SET status='approved', updated_at=? WHERE id=?",
                 (_now(), did))
    return vid


def approve(conn: sqlite3.Connection, did: int, *, root: Path,
            profile_data: Optional[dict] = None) -> int:
    """Approve a draft. With `profile_data` (already validated), the Profile is saved in the
    same transaction: if either fails, neither is kept."""
    _begin(conn)
    try:
        if profile_data is not None:
            profile._write(conn, profile_data)
        vid = _approve_in_tx(conn, did)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    _copy_artifacts(artifact_dir(root, "drafts", did), artifact_dir(root, "versions", vid))
    return vid


def undo(conn: sqlite3.Connection, expected_live: int, *, root: Path) -> int:
    """Go back one step: a new version holding the parent's content, whose own parent is the
    grandparent, so a second Undo goes further back instead of redoing."""
    _begin(conn)
    try:
        cur_live = live(conn)
        if cur_live is None or cur_live["id"] != expected_live:
            raise Conflict("The resume changed. Refresh and try again.")
        if cur_live["parent_id"] is None:
            raise Conflict("Nothing to undo.")
        if not can_undo(cur_live, conn):
            raise Conflict(UNDO_STOPS)
        p = get_version(conn, cur_live["parent_id"])
        source = TEMPLATE_SOURCE if p["source"] == TEMPLATE_SOURCE else "undo"
        vid = _insert_version(conn, p["content"], source, f"Undo to v{p['id']}", p["parent_id"])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    _copy_artifacts(artifact_dir(root, "versions", p["id"]), artifact_dir(root, "versions", vid))
    return vid


def recover(conn: sqlite3.Connection) -> int:
    """At worker start: drafts left drafting/checking are simply picked up again; a drafting
    one waiting for the usage limit retries now."""
    cur = conn.execute("UPDATE resume_drafts SET retry_after=NULL"
                       " WHERE status='drafting' AND retry_after IS NOT NULL")
    return cur.rowcount
