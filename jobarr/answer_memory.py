"""The user's own application answers, kept as memory facts (topic `answers`) so later runs
can reuse them. Deterministic: "Q: <question> — A: <answer>" in one fact, one fact per
normalized question (a changed answer replaces the old fact, which is archived).
Stdlib only."""

from __future__ import annotations

import re
import sqlite3
from typing import Optional

from . import freetext, memory

TOPIC = "answers"
MAX_Q = 120
_SEP = " — A: "

# Things that must not become memory: demographics, consent, secrets, and facts that change
# (offers, deadlines, start dates, pay).
_SKIP = re.compile(r"""\b(
    gender|pronouns?|race|ethnic\w*|veteran|disabilit\w*|sexual|orientation|demographic\w*|eeo|
    consent|privacy|gdpr|agree|acknowledg\w*|certify|attest|i\s+understand|
    password|passcode|secret|token|ssn|social\s+security|passport|
    offers?|deadline|start\s+date|earliest|notice\s+period|availab\w*|when\s+can\s+you|
    salary|compensation|expected\s+(pay|rate)|referr\w*
)\b""", re.I | re.X)
_SECRET_ANSWER = re.compile(r"\b(password|passcode)\s*[:=]", re.I)
_DATE_ANSWER = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(st|nd|rd|th)?\b)", re.I)


def _key(q: str) -> str:
    return re.sub(r"[^0-9a-z]+", " ", q.casefold()).strip()


def sensitive(question: str, answer: str) -> bool:
    return bool(_SKIP.search(question) or _SECRET_ANSWER.search(answer) or _DATE_ANSWER.search(answer))


def distill(question: str, answer: str) -> Optional[tuple[str, str]]:
    """(question key prefix, fact text), or None when it should not be remembered."""
    q = re.sub(r"\s+", " ", question or "").strip().rstrip("?:").strip()
    a = re.sub(r"\s+", " ", answer or "").strip()
    if not q or not a or sensitive(q, a):
        return None
    if len(q) > MAX_Q:
        q = freetext.fit_length(q, MAX_Q) or q[:MAX_Q]
    head = f"Q: {q}{_SEP}"
    a = freetext.fit_length(a, memory.MAX_FACT - len(head))
    if not a:
        return None
    return head, head + a


def remember(conn: sqlite3.Connection, question: str, answer: str, source: str = "answer") -> str:
    """Store or replace the fact for this question. Returns "added", "updated", "same" or
    "skipped". Never raises for bad input."""
    d = distill(question, answer)
    if d is None:
        return "skipped"
    head, fact = d
    key = _key(head[3:-len(_SEP)])
    for f in memory.list_facts(conn):
        if f["topic"] == TOPIC and f["fact"].startswith("Q: ") and _SEP in f["fact"] \
                and _key(f["fact"][3:].split(_SEP, 1)[0]) == key:
            if f["fact"].split(_SEP, 1)[1] == fact.split(_SEP, 1)[1]:
                return "same"
            try:
                memory.update_fact(conn, f["id"], fact=fact, source=source)
            except memory.MemoryError:
                return "skipped"
            return "updated"
    try:
        memory.add_fact(conn, TOPIC, fact, source)
    except memory.MemoryError:
        return "skipped"
    return "added"
