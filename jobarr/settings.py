"""User settings kept in jobhub.db (the runs DB), so they change without a rebuild.
Stdlib only: the worker reads them."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Optional

TAILOR_AT_ONCE = "tailor_at_once"
MIN_AT_ONCE, MAX_AT_ONCE = 1, 4
FOOTER_DEFAULT = "footer_default"
FEED_ENABLED = "feed_enabled"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def _clamp(n: int) -> int:
    return max(MIN_AT_ONCE, min(MAX_AT_ONCE, n))


def get_concurrency(conn: sqlite3.Connection, default: int) -> int:
    """How many runs to tailor at once: the saved value, else `default` (both clamped to 1-4)."""
    ensure_table(conn)
    row = conn.execute("SELECT value FROM settings WHERE key=?", (TAILOR_AT_ONCE,)).fetchone()
    try:
        return _clamp(int(row[0])) if row else _clamp(int(default))
    except (TypeError, ValueError):
        return _clamp(int(default))


def set_concurrency(conn: sqlite3.Connection, n) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or not MIN_AT_ONCE <= n <= MAX_AT_ONCE:
        raise ValueError("Pick a number from 1 to 4.")
    ensure_table(conn)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?,?,?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (TAILOR_AT_ONCE, str(n), now))
    return n


def get_value(conn: sqlite3.Connection, key: str) -> Optional[str]:
    ensure_table(conn)
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_value(conn: sqlite3.Connection, key: str, value: Optional[str]) -> None:
    """Save a value; None deletes the key."""
    ensure_table(conn)
    if value is None:
        conn.execute("DELETE FROM settings WHERE key=?", (key,))
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?,?,?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, str(value), now))


def get_bool(conn: sqlite3.Connection, key: str, default: bool) -> bool:
    """A saved on/off switch ("1" / "0"); `default` when never saved."""
    v = get_value(conn, key)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def set_bool(conn: sqlite3.Connection, key: str, value: bool) -> None:
    set_value(conn, key, "1" if value else "0")
