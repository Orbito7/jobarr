"""Single-password login gating ``/api``.

With ``JOBARR_PASSWORD`` (or the old ``JOBHUB_PASSWORD``) set, every ``/api/*`` route except login, logout and
session needs a signed session cookie. Without it the app stays open for
localhost dev (and run-starting routes report 503 via :func:`runs_enabled`).
"""

from __future__ import annotations

import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from flask import Blueprint, Flask, current_app, jsonify, request, session

from . import env

_OPEN_PATHS = {"/api/login", "/api/logout", "/api/session"}


def _password() -> str:
    return env.get("PASSWORD", "")


def runs_enabled() -> bool:
    """True when the app was created with a password. Uses the flag captured by
    :func:`init_auth` so it always agrees with the request gate."""
    return bool(current_app.config.get("JOBHUB_AUTH_REQUIRED", False))


UNLOCK_FOR = timedelta(minutes=15)


def password_ok(given: str) -> bool:
    """The Jobarr password check for Unlock layout. Without a password (localhost dev) any
    value unlocks."""
    if not runs_enabled():
        return True
    password = _password()
    return bool(password) and hmac.compare_digest(str(given).encode(), password.encode())


def unlock() -> datetime:
    """Unlock layout for 15 minutes (kept in the signed session cookie)."""
    until = datetime.now(timezone.utc) + UNLOCK_FOR
    session["unlock_until"] = until.isoformat(timespec="seconds")
    return until


def lock() -> None:
    session.pop("unlock_until", None)


def unlocked_until() -> Optional[datetime]:
    raw = session.get("unlock_until")
    if not raw:
        return None
    try:
        until = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return until if until > datetime.now(timezone.utc) else None


def init_auth(app: Flask) -> None:
    password = _password()
    secret = env.get("SECRET")
    if not secret:
        secret = secrets.token_hex(32) if password else "jobhub-localhost-dev"
    app.secret_key = secret
    app.config.update(
        JOBHUB_AUTH_REQUIRED=bool(password),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=env.get("COOKIE_SECURE") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    )

    bp = Blueprint("auth", __name__)

    @bp.post("/api/login")
    def login():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            body = {}
        given = str(body.get("password", ""))
        if password and hmac.compare_digest(given.encode(), password.encode()):
            session.clear()
            session["auth"] = True
            session.permanent = True
            return jsonify({"ok": True})
        time.sleep(1)
        return jsonify({"ok": False, "error": "Wrong password."}), 401

    @bp.post("/api/logout")
    def logout():
        session.clear()
        return jsonify({"ok": True})

    @bp.get("/api/session")
    def session_state():
        return jsonify({
            "auth_required": bool(password),
            "authenticated": bool(session.get("auth")) if password else True,
        })

    app.register_blueprint(bp)

    @app.before_request
    def _gate():
        if not password:
            return None
        path = request.path
        if (path == "/api" or path.startswith("/api/")) and path not in _OPEN_PATHS \
                and not path.startswith("/api/ext/"):
            if not session.get("auth"):
                return jsonify({"ok": False, "error": "login required"}), 401
        return None
