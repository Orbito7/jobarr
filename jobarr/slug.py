"""Slug helper. Stdlib only so worker-side modules can import it."""

from __future__ import annotations

import re


def slugify(*parts: str) -> str:
    """lowercase-hyphenated, matching jobHunt's `<company>-<role>` folders."""
    text = " ".join(p for p in parts if p)
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text or "job"
