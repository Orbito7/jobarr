#!/usr/bin/env python3
"""Fail if a tracked, non-excluded file holds a word from the public-word lists.

Lists (all under scripts/, all always excluded from the scan):
  public-words.txt    words that must never appear in a public file
  public-exclude.txt  path patterns left out of the scan (fnmatch on the whole
                      path; a trailing "/" means everything under it); a trailing
                      "# comment" is allowed
  public-allow.txt    "path::exact line" pairs that are allowed to hit

Two word lists live outside the repo and are read when present:
  personal list  default ~/.config/jobarr/private-words.txt, or JOBARR_PRIVATE_WORDS
                 (the old JOBHUB_PRIVATE_WORDS still works);
                 applied to every file
  extra list     path in JOBARR_EXTRA_WORDS (default: DEFAULT_EXTRA below; an older name still works);
                 applied everywhere except tests/feed/fixtures/ (third-party job data)
A missing list prints a note and the check still passes. Flags:
  --personal-only  check with the personal list alone (no extra list)
  --require-lists  a missing list fails the check and its path is named
  --also WORD / --skip PATTERN  one-off extra word / one-off skipped path (repeatable)
A hit prints `path:line` only, never the matched word.
Two lines are always allowed: the LICENSE line that starts `Copyright (c) ` and the
README.md line that starts `Made by ` (the credit). No other line in those files is.
Matching is case-insensitive and whole-word. A word ending `*` also matches when more
letters follow (`jord*` hits `jordanian`), a word starting `*` when letters come before,
and `*word*` matches anywhere; the star is not part of the match.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path

LIST_FILES = (
    "scripts/public-words.txt",
    "scripts/public-exclude.txt",
    "scripts/public-allow.txt",
)
DEFAULT_PRIVATE = "~/.config/jobarr/private-words.txt"
DEFAULT_EXTRA = "~/.config/jobarr/extra-words.txt"
# Third-party job data that uses an ordinary English word; only the extra list skips it.
EXTRA_SKIP = ("tests/feed/fixtures/",)
# Older names of the extra list variable (suffixes).
OLDER = {"EXTRA_WORDS": ("PORTAL_WORDS",)}
CREDIT_LINES = (("LICENSE", "Copyright (c) "), ("README.md", "Made by "))


def env_first(suffix: str, default: str, older: tuple[str, ...] = ()) -> str:
    """JOBARR_<suffix>, else the old JOBHUB_<suffix>, else an `older` suffix under either
    prefix, else `default`. Empty counts as unset."""
    for name in (suffix, *older):
        for prefix in ("JOBARR_", "JOBHUB_"):
            value = os.environ.get(prefix + name)
            if value:
                return value
    return default


def _regex(words: list[str]) -> re.Pattern[str] | None:
    words = sorted({w for w in words if w.strip("*")}, key=len, reverse=True)
    if not words:
        return None
    left, right = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
    alts = []
    for w in words:
        # A leading `*` drops the left-hand word boundary, a trailing `*` the right-hand one
        # (`*word*` matches anywhere); the star is not part of the match.
        core = w[1:] if w.startswith("*") else w
        core = core[:-1] if core.endswith("*") else core
        alts.append(("" if w.startswith("*") else left) + re.escape(core)
                    + ("" if w.endswith("*") else right))
    return re.compile("|".join(f"(?:{a})" for a in alts), re.IGNORECASE)


def scan_text(text: str, words: list[str]) -> list[str]:
    """The matched substrings of `text`, in order."""
    rx = _regex(words)
    return [m.group(0) for m in rx.finditer(text)] if rx else []


def _excluded(path: str, patterns: list[str]) -> bool:
    for p in patterns:
        if p.endswith("/"):
            if path.startswith(p):
                return True
        elif fnmatch.fnmatch(path, p):
            return True
    return False


def files_in_set(root: Path, exclude: list[str]) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        check=True, capture_output=True, text=True,
    ).stdout
    paths = [p for p in out.split("\0") if p]
    return sorted(
        p for p in paths
        if p not in LIST_FILES and not _excluded(p, exclude) and (root / p).is_file()
    )


def _credit_line(path: str, line: str) -> bool:
    return any(path == p and line.startswith(prefix) for p, prefix in CREDIT_LINES)


def scan(root: Path, files: list[str], words: list[str], exclude: list[str],
         allow: set[tuple[str, str]], extra: list[str] | None = None,
         ) -> list[tuple[str, int, str, str]]:
    """Hits as (path, line_no, word, line). `words` apply to every file, `extra`
    words to every file except those under EXTRA_SKIP."""
    rx = _regex(words)
    extra_rx = _regex(extra or [])
    hits: list[tuple[str, int, str, str]] = []
    if rx is None and extra_rx is None:
        return hits
    for path in files:
        if path in LIST_FILES or _excluded(path, exclude):
            continue
        try:
            data = (root / path).read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            if (path, line.strip()) in allow or _credit_line(path, line):
                continue
            rxs = [r for r in (rx, None if _excluded(path, list(EXTRA_SKIP)) else extra_rx)
                   if r is not None]
            for r in rxs:
                for m in r.finditer(line):
                    hits.append((path, n, m.group(0), line))
    return hits


def _read_list(path: Path) -> list[str]:
    """Lines of a list file: blank lines and whole-line # comments dropped."""
    if not path.is_file():
        return []
    lines = (ln.rstrip("\n") for ln in path.read_text(encoding="utf-8").splitlines())
    return [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


def _read_exclude(path: Path) -> list[str]:
    return [ln.split("#", 1)[0].strip() for ln in _read_list(path)
            if ln.split("#", 1)[0].strip()]


def _read_allow(path: Path) -> set[tuple[str, str]]:
    out = set()
    for ln in _read_list(path):
        if "::" in ln:
            p, line = ln.split("::", 1)
            out.add((p.strip(), line.strip()))
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # --also WORD (a word to check this once, e.g. one too common for the list) and
    # --skip PATTERN (a path pattern left out this once), both repeatable
    also: list[str] = []
    skip: list[str] = []
    while "--also" in argv or "--skip" in argv:
        i = min(argv.index(f) for f in ("--also", "--skip") if f in argv)
        (also if argv[i] == "--also" else skip).append(argv[i + 1])
        del argv[i:i + 2]
    personal_only = "--personal-only" in argv
    require = "--require-lists" in argv
    argv = [a for a in argv if a not in ("--personal-only", "--require-lists")]
    root = Path(argv[0]) if argv else Path(__file__).resolve().parents[1]
    words = [w.strip() for w in _read_list(root / "scripts/public-words.txt")] + also
    extra: list[str] = []
    missing = False
    for label, env, default, wanted, dest in (
        ("private", "PRIVATE_WORDS", DEFAULT_PRIVATE, True, words),
        ("extra", "EXTRA_WORDS", DEFAULT_EXTRA, not personal_only, extra),
    ):
        if not wanted:
            continue
        path = Path(os.path.expanduser(env_first(env, default, OLDER.get(env, ()))))
        if path.is_file():
            dest += [w.strip() for w in _read_list(path)]
        elif require:
            print(f"public check: {label} word list not found at {path} (--require-lists)")
            missing = True
        else:
            print(f"public check: {label} word list not found at {path}; "
                  "it was not used")
    if missing:
        return 1
    exclude = _read_exclude(root / "scripts/public-exclude.txt") + skip
    allow = _read_allow(root / "scripts/public-allow.txt")
    files = files_in_set(root, exclude)
    hits = scan(root, files, words, exclude, allow, extra)
    if not hits:
        print(f"public check: clean ({len(files)} files)")
        return 0
    for path, n, _word, _line in hits:
        print(f"{path}:{n}")
    print(f"public check: {len(hits)} hit(s) in {len({h[0] for h in hits})} file(s)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
