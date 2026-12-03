"""File locks shared by the web app and the background worker (stdlib only)."""

from __future__ import annotations

import fcntl
import os


def manual_session_active(lock_path: str) -> bool:
    """True iff a non-blocking LOCK_EX on `lock_path` fails. Missing file means
    False. The lock is released immediately. Opened read-only (flock works on
    any fd) so a lock file we cannot write, e.g. one root created, still counts."""
    try:
        fd = os.open(lock_path, os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)
