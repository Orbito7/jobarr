"""Generic file names for a run's documents."""

from __future__ import annotations

import re

_ORG_DROP = {"inc", "ltd", "limited", "corp", "corporation", "the", "of", "and", "co"}
_ROLE_DROP = {"coop", "intern", "internship", "student", "position", "and", "of", "the", "for"}


def _org_part(organization: str) -> str:
    acronym = re.search(r"\(([A-Za-z0-9]{2,})\)", organization)
    if acronym:
        return acronym.group(1)[:20]
    words = [w for w in re.split(r"[^A-Za-z0-9]+", organization)
             if w and w.lower() not in _ORG_DROP]
    part = "".join(w if w.isupper() else w[0].upper() + w[1:] for w in words[:2])
    return part[:20] or "Org"


def _role_part(title: str) -> str:
    t = re.sub(r"\bco-op\b", " ", title.strip(), flags=re.I)
    words = [w for w in re.split(r"[^A-Za-z0-9]+", t) if w and w.lower() not in _ROLE_DROP]
    return "".join(w[0].upper() for w in words) or "Role"


def file_stem(organization: str, title: str) -> str | None:
    """The <Name> in <Prefix>Resume<Name> for a posting; None when both are blank."""
    if not (organization or "").strip() and not (title or "").strip():
        return None
    return _org_part(organization or "") + _role_part(title or "")
