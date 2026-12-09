"""Memory: confirmed facts about the user that every headless run reads.

Facts live in the runs DB (`memory` table). The worker writes them to
`<out>/memory.md` before each run, and a `done` revise returns
`memory_updates` (the user's answers cleaned into facts) that are applied here.
Nothing is hard-deleted: archive and restore. Stdlib only, so the worker can
import it.

CLI: `python -m jobarr.memory import <seed.json>` (a list of {"topic", "fact"}).
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from typing import Optional

from . import runs

TOPICS = ("eligibility", "languages", "cloud", "testing", "ai", "data", "it", "answers", "other", "letter-prefs")
MAX_FACT = 400
MAX_UPDATES = 20
_COLS = "id, topic, fact, source, created_at, updated_at, archived"


class MemoryError(ValueError):
    """A topic or fact that breaks the rules. The message is shown as-is."""


def _now() -> str:
    return runs._now()


def _norm(fact: str) -> str:
    return re.sub(r"\s+", " ", fact).strip().casefold()


def _check_topic(topic: object) -> str:
    if topic not in TOPICS:
        raise MemoryError(f"topic must be one of {', '.join(TOPICS)}")
    return topic  # type: ignore[return-value]


def _check_fact(fact: object) -> str:
    if not isinstance(fact, str) or not fact.strip():
        raise MemoryError("fact can't be empty")
    # one line: a newline in a fact could fake a heading or entry in memory.md
    fact = re.sub(r"\s+", " ", fact).strip()
    if len(fact) > MAX_FACT:
        raise MemoryError(f"fact is longer than {MAX_FACT} characters")
    return fact


def _row(r: sqlite3.Row) -> dict:
    return dict(r)


def get_fact(conn: sqlite3.Connection, fact_id: int) -> Optional[dict]:
    r = conn.execute(f"SELECT {_COLS} FROM memory WHERE id=?", (fact_id,)).fetchone()
    return _row(r) if r is not None else None


def list_facts(conn: sqlite3.Connection, *, include_archived: bool = False) -> list[dict]:
    where = "" if include_archived else " WHERE archived=0"
    rows = [_row(r) for r in conn.execute(f"SELECT {_COLS} FROM memory{where} ORDER BY id")]
    rows.sort(key=lambda f: (TOPICS.index(f["topic"]) if f["topic"] in TOPICS else len(TOPICS), f["id"]))
    return rows


def _find_active(conn: sqlite3.Connection, fact: str) -> Optional[int]:
    key = _norm(fact)
    for r in conn.execute("SELECT id, fact FROM memory WHERE archived=0"):
        if _norm(r["fact"]) == key:
            return r["id"]
    return None


def add_fact(conn: sqlite3.Connection, topic: str, fact: str, source: str) -> int:
    """New fact's id, or the id of an active fact with the same text."""
    topic, fact = _check_topic(topic), _check_fact(fact)
    if (existing := _find_active(conn, fact)) is not None:
        return existing
    now = _now()
    cur = conn.execute(
        "INSERT INTO memory (topic, fact, source, created_at, updated_at) VALUES (?,?,?,?,?)",
        (topic, fact, source, now, now))
    return int(cur.lastrowid)


def update_fact(conn: sqlite3.Connection, fact_id: int, *, topic: Optional[str] = None,
                fact: Optional[str] = None, source: Optional[str] = None) -> Optional[int]:
    """The id of the fact as it now stands, or None if it is missing or archived.

    A changed text never overwrites: the old row is archived (restorable) and the new text
    becomes a new fact with `source`, the old row's created_at and (unless given) its topic,
    like Claude's rewrites in `_apply`. A topic-only change edits the row in place and keeps
    its source. Nothing changed: nothing is written. Raises MemoryError for a bad value, or
    when another active fact already says the same thing."""
    topic = _check_topic(topic) if topic is not None else None
    fact = _check_fact(fact) if fact is not None else None
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        out = _update(conn, fact_id, topic, fact, source)
        if own:
            conn.execute("COMMIT")
    except BaseException:
        if own:
            conn.execute("ROLLBACK")
        raise
    return out


def _update(conn: sqlite3.Connection, fact_id: int, topic: Optional[str],
            fact: Optional[str], source: Optional[str]) -> Optional[int]:
    old = get_fact(conn, fact_id)
    if old is None or old["archived"]:
        return None
    topic = topic or old["topic"]
    if fact is None or fact == old["fact"]:
        if topic != old["topic"]:
            conn.execute("UPDATE memory SET topic=?, updated_at=? WHERE id=?",
                         (topic, _now(), fact_id))
        return fact_id
    archive_fact(conn, fact_id)
    if _find_active(conn, fact) is not None:
        raise MemoryError("Another fact already says this.")  # rolled back: nothing archived
    cur = conn.execute(
        "INSERT INTO memory (topic, fact, source, created_at, updated_at) VALUES (?,?,?,?,?)",
        (topic, fact, source or old["source"], old["created_at"], _now()))
    return int(cur.lastrowid)


def archive_fact(conn: sqlite3.Connection, fact_id: int) -> bool:
    cur = conn.execute("UPDATE memory SET archived=1 WHERE id=? AND archived=0", (fact_id,))
    return cur.rowcount > 0


def restore_fact(conn: sqlite3.Connection, fact_id: int) -> bool:
    cur = conn.execute("UPDATE memory SET archived=0 WHERE id=? AND archived=1", (fact_id,))
    return cur.rowcount > 0


def clean_updates(raw: object) -> list[dict]:
    """The valid items of a revise's `memory_updates`, at most MAX_UPDATES. Never raises."""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if len(out) >= MAX_UPDATES:
            break
        if not isinstance(item, dict):
            continue
        try:
            fact = _check_fact(item.get("fact"))
            if item.get("op") == "add":
                out.append({"op": "add", "topic": _check_topic(item.get("topic")), "fact": fact})
            elif item.get("op") == "update":
                fid = item.get("id")
                if isinstance(fid, int) and not isinstance(fid, bool) and fid > 0:
                    out.append({"op": "update", "id": fid, "fact": fact})
        except MemoryError:
            continue
    return out


def apply_updates(conn: sqlite3.Connection, updates: list[dict], run_id: int) -> dict:
    """Apply cleaned updates with source `answer:<run_id>`. A duplicate add counts as neither."""
    res = {"added": 0, "updated": 0, "rejected": 0}
    source = f"answer:{run_id}"
    cleaned = clean_updates(updates)
    # One write transaction: with several runs at once, two revises could otherwise both find
    # a fact missing and both add it.
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        _apply(conn, cleaned, source, res)
        if own:
            conn.execute("COMMIT")
    except BaseException:
        if own:
            conn.execute("ROLLBACK")
        raise
    return res


def _apply(conn: sqlite3.Connection, cleaned: list[dict], source: str, res: dict) -> None:
    for u in cleaned:
        if u["op"] == "add":
            before = _find_active(conn, u["fact"])
            if before is None:
                add_fact(conn, u["topic"], u["fact"], source)
                res["added"] += 1
        else:
            # Claude's rewrite never destroys the old text: it is archived (restorable)
            # and the new text becomes a fresh fact under the same topic.
            old = get_fact(conn, u["id"])
            if old is None or old["archived"]:
                res["rejected"] += 1
                continue
            archive_fact(conn, old["id"])
            add_fact(conn, old["topic"], u["fact"], source)
            res["updated"] += 1


def render_markdown(facts: list[dict], today: str, omitted: int = 0) -> str:
    lines = [
        "# Memory: confirmed facts about the candidate",
        "",
        f"Today: {today}. Each fact shows its id and when it was added and last updated.",
        "When two facts disagree, the more recently updated one wins.",
        "",
    ]
    if omitted > 0:
        lines.insert(4, f"Relevant subset for this job: {len(facts)} facts shown, {omitted} omitted "
                        "as not relevant here. A fact's absence is not a confirmed no.")
    if not facts:
        lines.append("No facts yet.")
        return "\n".join(lines) + "\n"
    topic = None
    for f in facts:
        if f["topic"] != topic:
            if topic is not None:
                lines.append("")
            topic = f["topic"]
            lines.append(f"## {topic}")
        lines.append(f"- [m{f['id']}, added {f['created_at'][:10]}, "
                     f"updated {f['updated_at'][:10]}] {f['fact']}")
    return "\n".join(lines) + "\n"


def import_seed(conn: sqlite3.Connection, items: list[dict]) -> int:
    """Add seed facts, skipping invalid ones and ones already there. Returns how many were new."""
    n = 0
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            fact = _check_fact(item.get("fact"))
            topic = _check_topic(item.get("topic"))
        except MemoryError:
            continue
        if _find_active(conn, fact) is None:
            add_fact(conn, topic, fact, "seed")
            n += 1
    return n


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "import":
        print("usage: python -m jobarr.memory import <seed.json>", file=sys.stderr)
        return 2
    from .config import load_config

    with open(argv[1], encoding="utf-8") as f:
        items = json.load(f)
    conn = runs.connect(load_config().runs.runs_db)
    try:
        n = import_seed(conn, items)
    finally:
        conn.close()
    print(f"imported {n} of {len(items)} facts")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
