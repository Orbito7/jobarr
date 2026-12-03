#!/usr/bin/env python3
"""Fail if a file holds a secret-shaped string.

Usage: secrets_scan.py [ROOT]   (scans the files `git ls-files` lists under ROOT, or all files if ROOT is no git checkout)

Kinds: private key, discord webhook, anthropic key, github token, aws key, and
assigned secret (an upper-case NAME ending PASSWORD, SECRET, TOKEN, _KEY or WEBHOOK,
then `=` or `:`, then a value of 16 or more characters). Placeholder values are not
hits: a value with a space, bracket, `$`, `://` or `<`; an UPPER_SNAKE_CASE
name (underscore-joined words; an env-var name); all `X`; `changeme`;
`example`; one that starts `your-`; or, for a `_KEY` name only, lower-case words joined by - _ or . A line with `# not a secret` or
`// not a secret` is skipped. Binary files are skipped.
A hit prints `path:line: kind` only, never the matched text.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

MARKERS = ("# not a secret", "// not a secret")

_SIMPLE = (
    ("discord webhook", re.compile(r"https://discord\.com/api/webhooks/\d")),
    ("anthropic key", re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("github token", re.compile(r"(?:ghp_|gho_|ghs_|github_pat_)\w{20,}")),
    ("aws key", re.compile(r"AKIA[A-Z0-9]{16}")),
)
# NAME, optional closing quote, `=` or `:`, then a quoted value or a bare one.
_ASSIGN = re.compile(
    r"""(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*(PASSWORD|SECRET|TOKEN|_KEY|WEBHOOK)["']?\s*[=:]\s*"""
    r"""(?:"([^"]*)"|'([^']*)'|([^\s"',;]+))"""
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
# Lower-case words joined by - _ or . (a storage key or a slug) have no digits to hide a secret in.
_WORDS = re.compile(r"[a-z]+(?:[-_.][a-z]+)+")
# An env-var name such as JOBWATCH_WEBHOOK is the name of a setting, not its value:
# underscore-joined words, each with at most one trailing digit. Hex and base32 do not fit.
_IDENTIFIER = re.compile(r"[A-Z]+[0-9]?(?:_[A-Z]+[0-9]?)+")
_NOT_A_VALUE = re.compile(r"""[\s\[\]{}()$<]|://""")


def _is_secret_value(value: str, suffix: str) -> bool:
    if len(value) < 16 or _NOT_A_VALUE.search(value):
        return False
    if _IDENTIFIER.fullmatch(value):
        return False
    if set(value) == {"X"} or value.lower() in ("changeme", "example"):
        return False
    if suffix == "_KEY" and _WORDS.fullmatch(value):
        return False  # a storage-key constant; only _KEY names get this
    return not value.startswith("your-")


def _kinds(line: str) -> list[str]:
    found = []
    if _PRIVATE_KEY.search(line):
        found.append("private key")
    found += [kind for kind, rx in _SIMPLE if rx.search(line)]
    for m in _ASSIGN.finditer(line):
        if _is_secret_value(next(g for g in m.groups()[1:] if g is not None), m.group(1)):
            found.append("assigned secret")
            break
    return found


def scan(root: Path, files: list[str]) -> list[tuple[str, int, str]]:
    """Return (path, line_no, kind) for every secret-shaped line in `files` under `root`."""
    hits = []
    for rel in files:
        try:
            data = (Path(root) / rel).read_bytes()
        except OSError:
            continue
        if b"\0" in data:
            continue
        for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if any(m in line for m in MARKERS):
                continue
            hits += [(rel, n, kind) for kind in _kinds(line)]
    return hits


def _tracked(root: Path) -> list[str]:
    """Tracked files under root; every file outside a git checkout."""
    done = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True
    )
    if done.returncode == 0:
        return [p for p in done.stdout.decode().split("\0") if p]
    return sorted(
        str(p.relative_to(root)) for p in Path(root).rglob("*") if p.is_file() and ".git" not in p.parts
    )


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(argv[0]) if argv else Path(__file__).resolve().parents[1]
    files = _tracked(root)
    hits = scan(root, files)
    for path, n, kind in hits:
        print(f"{path}:{n}: {kind}")
    if hits:
        return 1
    print(f"secrets scan: clean ({len(files)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
