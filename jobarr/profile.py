"""The Profile: one person's details, kept in jobarr.db under the settings key `profile`.
Stdlib only (plus jobarr.settings): the headless worker imports it."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Optional

from . import settings

FIELDS = ("full_name", "short_name", "email", "phone", "signoff", "links")
KEY = "profile"
REFRESH_KEY = "resume.refresh"  # "1" = the Resume page needs rebuilding from the Profile
MAX_LINKS = 3

_URL_OK = re.compile(r"^[A-Za-z0-9:/._?=&+@-]*$")  # the set resume_tex._URL_OK allows
_EMAIL_OK = re.compile(r"^[A-Za-z0-9@._+-]+$")
_PHONE_OK = re.compile(r"^[0-9 +\-().]*$")
_ALNUM = re.compile(r"[^A-Za-z0-9]")


class ProfileError(ValueError):
    """A bad Profile field; `.field` names it."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def format_phone(text: str) -> str:
    """A North American number (10 digits, or 11 starting with 1) becomes NNN-NNN-NNNN.
    Anything else is returned as typed, trimmed."""
    t = text.strip()
    digits = re.sub(r"\D", "", t)
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    if len(digits) == 10 and re.fullmatch(r"[0-9 +\-().]*", t) and "x" not in t.lower():
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return t


def _text(data: dict, field: str) -> str:
    v = data.get(field, "")
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise ProfileError(field, f"{field} must be text.")
    return v.strip()


def _line(field: str, label: str, v: str, lo: int, hi: int) -> str:
    if len(v) < lo or len(v) > hi:
        raise ProfileError(field, f"{label} must be {lo} to {hi} characters." if lo else
                           f"{label} can be at most {hi} characters.")
    if not all(c.isprintable() for c in v):
        raise ProfileError(field, f"{label} cannot hold a line break, tab or other control character.")
    return v


def validate(data: dict) -> dict:
    """Check and tidy a Profile without storing it. Raises ProfileError (with .field)."""
    if not isinstance(data, dict):
        raise ProfileError("", "Send the Profile as an object.")
    full_name = _line("full_name", "Name", _text(data, "full_name"), 1, 80)
    signoff = _line("signoff", "Sign-off", _text(data, "signoff"), 0, 80)
    short = _text(data, "short_name")
    if not short:
        words = full_name.split()
        short = _ALNUM.sub("", words[0]) if words else ""
    if not 1 <= len(short) <= 20 or _ALNUM.search(short):
        raise ProfileError("short_name", "Short name must be 1 to 20 letters or digits.")
    email = _text(data, "email")
    if (email.count("@") != 1 or len(email) > 120 or not _EMAIL_OK.match(email)
            or email.startswith("@") or email.endswith("@")):
        raise ProfileError("email", "Enter an email like name@example.com (letters, digits and . _ + - only).")
    phone = _text(data, "phone")
    if len(phone) > 30 or not _PHONE_OK.match(phone):
        raise ProfileError("phone", "Phone can use digits, space, + - ( ) . and be at most 30 characters.")
    phone = format_phone(phone)
    raw = data.get("links") or []
    if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
        raise ProfileError("links", "Links must be a list of web addresses.")
    links = [x.strip() for x in raw if x.strip()]
    if len(links) > MAX_LINKS:
        raise ProfileError("links", f"At most {MAX_LINKS} links.")
    for u in links:
        if not u.startswith(("http://", "https://")) or len(u) > 120 or not _URL_OK.match(u):
            raise ProfileError("links", "Each link must start with http:// or https://, "
                               "use only letters, digits and : / . _ ? = & + @ -, and be at most 120 characters.")
    return {"full_name": full_name, "short_name": short, "email": email, "phone": phone,
            "signoff": signoff, "links": links}


def get(conn: sqlite3.Connection) -> Optional[dict]:
    raw = settings.get_value(conn, KEY)
    if not raw:
        return None
    try:
        p = json.loads(raw)
    except ValueError:
        return None
    return p if isinstance(p, dict) else None


def _write(conn: sqlite3.Connection, new: dict) -> Optional[dict]:
    """Store an already-validated Profile inside the caller's transaction; returns the previous."""
    previous = get(conn)
    settings.set_value(conn, KEY, json.dumps(new, ensure_ascii=False))
    return previous


def save(conn: sqlite3.Connection, data: dict) -> tuple[dict, Optional[dict]]:
    """Validate and store. Returns (new, previous); previous is None on the first save."""
    new = validate(data)
    settings.ensure_table(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        previous = _write(conn, new)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return new, previous


def is_complete(p: Optional[dict]) -> bool:
    return bool(p) and all(str(p.get(k) or "").strip() for k in ("full_name", "short_name", "email"))


_TEX = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "|": r"\textbar{}", "<": r"\textless{}", ">": r"\textgreater{}",
        "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def tex_escape(text: str) -> str:
    return "".join(_TEX.get(c, c) for c in text)


def link_text(url: str) -> str:
    return re.sub(r"^https?://", "", url).rstrip("/")


def render_header(p: dict) -> str:
    links = list(p.get("links") or [])

    def href(u: str) -> str:
        return rf"\href{{{u}}}{{{tex_escape(link_text(u))}}}"

    email = p["email"]
    first = [href(links[0])] if links else []
    if p.get("phone"):
        first.append(tex_escape(p["phone"]))
    rest = [rf"\href{{mailto:{email}}}{{{tex_escape(email)}}}"] + [href(u) for u in links[1:]]
    lines = [" $|$ ".join(first)] if first else []
    lines += rest
    small = "\\small "
    body = ["  " + (small if i == 0 else "") + ln + (" $|$" if i < len(lines) - 1 else "")
            for i, ln in enumerate(lines)]
    return "\n".join([r"\begin{center}",
                      rf"  {{\LARGE \textbf{{{tex_escape(p['full_name'])}}}}} \\",
                      *body, r"\end{center}"])


def footer_path(cfg) -> Path:
    from .resume_store import resume_dir
    return resume_dir(cfg) / "footer.png"


def doc_prefix(conn: sqlite3.Connection) -> str:
    """Document-name prefix: the Profile's short name, else "" (never raises)."""
    p = get(conn)
    return (p or {}).get("short_name", "") or ""
