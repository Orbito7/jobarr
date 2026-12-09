"""Which memory facts a run gets. Stdlib only, deterministic.

The worker used to write every active fact to `<out>/memory.md`. Now each run gets a relevant
subset, so a growing memory does not cost tokens on every run:

1. core topics (CORE_TOPICS) always, then facts the user's change request mentions (revise),
2. topic-specific facts (TOPIC_KEYWORDS) when the job text mentions the topic,
3. `answers` facts, only when the run has form questions, best word overlap first (top MAX_ANSWERS),
4. `other` facts that share words with the job text (top MAX_OTHER).

All of it is capped at MEMORY_BUDGET characters of fact lines, in that priority order. With no
job text at all, topic-specific facts count as relevant (we cannot tell), still within the budget.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from . import memory

MEMORY_BUDGET = 6000  # characters of fact lines in memory.md
MAX_ANSWERS = 8
MAX_OTHER = 10
MIN_OTHER_OVERLAP = 2  # shared words an `other` fact needs with the job text
MIN_CHANGE_OVERLAP = 2  # shared words a fact needs with a change request to count as mentioned
CORE_TOPICS = ("eligibility", "letter-prefs")
# Regex-free keyword lists; matched as whole words (or phrases) in the lower-cased job text.
TOPIC_KEYWORDS = {
    "languages": (
        "python", "java", "javascript", "typescript", "c#", "c++", ".net", "dotnet", "golang", "go",
        "rust", "ruby", "php", "kotlin", "swift", "scala", "react", "angular", "vue", "node",
        "node.js", "django", "flask", "spring", "laravel", "frontend", "front-end", "backend",
        "back-end", "full-stack", "fullstack", "programming", "software engineer", "developer",
    ),
    "cloud": (
        "aws", "gcp", "azure", "google cloud", "cloud", "kubernetes", "k8s", "docker", "terraform",
        "ansible", "devops", "sre", "ci/cd", "jenkins", "helm", "lambda", "infrastructure",
        "linux", "serverless",
    ),
    "testing": (
        "test", "tests", "testing", "qa", "quality assurance", "selenium", "cypress", "playwright",
        "pytest", "jest", "junit", "tdd", "bdd", "automation", "scrum", "agile", "kanban", "sdet",
    ),
    "ai": (
        "ai", "ml", "llm", "llms", "machine learning", "deep learning", "nlp", "genai", "gen ai",
        "generative", "openai", "pytorch", "tensorflow", "prompt", "rag", "neural", "claude",
        "artificial intelligence", "copilot",
    ),
    "data": (
        "data", "analytics", "analyst", "sql", "etl", "bi", "tableau", "power bi", "powerbi",
        "pandas", "spark", "warehouse", "dashboard", "dashboards", "statistics", "excel",
        "postgres", "postgresql", "mysql", "database",
    ),
    "it": (
        "it support", "helpdesk", "help desk", "service desk", "desktop support", "hardware",
        "troubleshooting", "windows", "macos", "active directory", "office 365", "microsoft 365",
        "m365", "sysadmin", "system administrator", "network", "networking", "printer", "onsite",
        "technician", "itil", "vpn",
    ),
}
_STOP = frozenset("""
the and for with that this from have has had are was were will would can could you your our their
about into over under than then them they his her its not but all any more most other some such
only own same too very also just who what when where which while who how why per via etc use used
using work works working job role team years year experience ability strong good new within across
""".split())
_WORD = re.compile(r"[a-z0-9][a-z0-9+#.\-]*[a-z0-9+#]|[a-z0-9]")


def _words(text: str) -> set:
    out = set()
    for w in _WORD.findall(text.casefold()):
        w = w.strip(".-")
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if len(w) >= 3 and w not in _STOP:
            out.add(w)
    return out


def _keyword_patterns() -> dict:
    out = {}
    for topic, words in TOPIC_KEYWORDS.items():
        alt = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        out[topic] = re.compile(rf"(?<![a-z0-9+#])(?:{alt})(?![a-z0-9+#])")
    return out


_PATTERNS = _keyword_patterns()


def topics_in(text: str) -> set:
    """The topic-specific topics whose keywords appear in `text`."""
    low = text.casefold()
    return {t for t, p in _PATTERNS.items() if p.search(low)}


def _cost(f: dict) -> int:
    return len(f["fact"]) + 40  # the rendered line also carries "[m12, added ..., updated ...] "


def select(facts: list, *, jd_text: str = "", questions: Iterable[str] = (),
           change_request: str = "", budget: int = MEMORY_BUDGET) -> list:
    """The facts for one run, in the input order. `facts` are active facts (list_facts order)."""
    questions = [q for q in questions if isinstance(q, str) and q.strip()]
    jd_words = _words(jd_text)
    q_words = _words(" ".join(questions))
    chg_words = _words(change_request)
    chg_ids = {int(m) for m in re.findall(r"\bm(\d+)\b", change_request.casefold())}
    wanted_topics = topics_in(jd_text) if jd_text.strip() else set(TOPIC_KEYWORDS)
    if change_request:
        wanted_topics |= topics_in(change_request)

    tiers: list = [[], [], [], [], []]
    answers, other = [], []
    for f in facts:
        topic, fw = f["topic"], None
        if topic in CORE_TOPICS:
            tiers[0].append(f)
            continue
        fw = _words(f["fact"])
        if change_request and (f["id"] in chg_ids or len(fw & chg_words) >= MIN_CHANGE_OVERLAP):
            tiers[1].append(f)
        elif topic in TOPIC_KEYWORDS:
            if topic in wanted_topics:
                tiers[2].append((-len(fw & jd_words), f))
        elif topic == "answers":
            if questions and (n := len(fw & q_words)) > 0:
                answers.append((-n, f))
        elif topic == "other":
            if len(fw & jd_words) >= MIN_OTHER_OVERLAP:
                other.append((-len(fw & jd_words), f))
        # unknown topics (not in TOPICS) are never routed
    tiers[2] = [f for _, f in sorted(tiers[2], key=lambda p: (p[0], p[1]["id"]))]
    tiers[3] = [f for _, f in sorted(answers, key=lambda p: (p[0], p[1]["id"]))[:MAX_ANSWERS]]
    tiers[4] = [f for _, f in sorted(other, key=lambda p: (p[0], p[1]["id"]))[:MAX_OTHER]]

    chosen, used = set(), 0
    for tier in tiers:
        for f in tier:
            c = _cost(f)
            if used + c <= budget:
                chosen.add(f["id"])
                used += c
    return [f for f in facts if f["id"] in chosen]


def render(all_facts: list, today: str, **kw) -> str:
    """memory.md for a run: the routed subset, with a one-line header when facts were left out."""
    picked = select(all_facts, **kw)
    return memory.render_markdown(picked, today, omitted=len(all_facts) - len(picked))
