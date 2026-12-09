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
  --check-commits RANGE  also scan every commit in a git range (see below)
A hit prints `path:line` only, never the matched word.
On the LICENSE line that starts `Copyright (c) ` and the README.md line that starts
`Made by ` only the configured credit name is exempt (JOBARR_CREDIT_NAME or
--credit-name NAME); the rest of the line is still scanned. With no name configured
nothing is exempt.
Matching is case-insensitive and whole-word. A word ending `*` also matches when more
letters follow (`jord*` hits `jordanian`), a word starting `*` when letters come before,
and `*word*` matches anywhere; the star is not part of the match.

What is matched, beyond the plain word:
  * spaces in an entry also match `-` `_` `.` `/` `%20` or runs of whitespace, and the
    whole file is scanned again with newlines collapsed (a comment marker at the start
    of a wrapped line is dropped), so a phrase wrapped over lines is caught;
  * an entry of 7+ digits also matches the same digits with spaces, dots, dashes,
    parens and an optional leading +1 / 1;
  * a line is also scanned after `urllib.parse.unquote` and with each base64 run
    (`[A-Za-z0-9+/]{16,}={0,2}`) that decodes to printable text decoded;
  * UTF-16 files (BOM) are decoded; PNG/JPEG/WebP metadata (PNG text chunks, EXIF and
    XMP strings) is scanned; PDFs go through `pdftotext` and `pdfinfo` and fail closed
    (exit 1, with a message) when those tools are missing; zip/xpi member names and
    text members are scanned; any other binary is skipped and counted under
    "not text-checked: N files";
  * file names are scanned, and the LIST_FILES are scanned with the personal and extra
    lists (never the public list, which they hold).

Commit history: `--check-commits RANGE` scans author and committer names and emails,
the message, and the names and blobs changed, of every commit in a `git log` range
(in addition to the tree scan). For .git/hooks/pre-push (stdin: `local_ref local_sha
remote_ref remote_sha` per line):

    #!/bin/sh
    zero=0000000000000000000000000000000000000000
    while read -r local_ref local_sha remote_ref remote_sha; do
      [ "$local_sha" = "$zero" ] && continue        # a branch delete
      if [ "$remote_sha" = "$zero" ]; then range="$local_sha --not --remotes"
      else range="$remote_sha..$local_sha"; fi
      python3 scripts/check_public.py --require-lists --check-commits "$range" || exit 1
    done

By hand, for a branch with an upstream: `--check-commits '@{u}..HEAD'`. A range git
cannot resolve fails the check.
"""

from __future__ import annotations

import base64
import binascii
import bisect
import fnmatch
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import zipfile
import zlib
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
# (path, line prefix): on such a line only the configured credit name is exempt.
CREDIT_LINES = (("LICENSE", "Copyright (c) "), ("README.md", "Made by "))

# What a space inside an entry also matches.
SEP = r"(?:\s|%20|[-_./])+"
PHONE_SEP = r"[\s.\-()]*"
B64_RUN = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
MAX_MEMBER = 50_000_000
MAX_MEMBERS = 5000
MAX_DEPTH = 3
ZERO_SHA = "0" * 40


def env_first(suffix: str, default: str, older: tuple[str, ...] = ()) -> str:
    """JOBARR_<suffix>, else the old JOBHUB_<suffix>, else an `older` suffix under either
    prefix, else `default`. Empty counts as unset."""
    for name in (suffix, *older):
        for prefix in ("JOBARR_", "JOBHUB_"):
            value = os.environ.get(prefix + name)
            if value:
                return value
    return default


def _alt(w: str) -> str:
    left, right = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
    # A leading `*` drops the left-hand word boundary, a trailing `*` the right-hand one
    # (`*word*` matches anywhere); the star is not part of the match.
    core = w[1:] if w.startswith("*") else w
    core = core[:-1] if core.endswith("*") else core
    core = core.strip()
    if core.isascii() and core.isdigit() and len(core) >= 7:
        # A phone-like entry: the same digits with separators and an optional +1 / 1.
        return (r"(?<!\d)(?:\+?1" + PHONE_SEP + ")?" + PHONE_SEP.join(core) + r"(?!\d)")
    body = SEP.join(re.escape(p) for p in core.split())
    return ("" if w.startswith("*") else left) + body + ("" if w.endswith("*") else right)


def _regex(words: list[str]) -> re.Pattern[str] | None:
    words = sorted({w for w in words if w.strip("*").strip()}, key=len, reverse=True)
    if not words:
        return None
    return re.compile("|".join(f"(?:{_alt(w)})" for w in words), re.IGNORECASE)


def scan_text(text: str, words: list[str]) -> list[str]:
    """The matched substrings of `text`, in order."""
    rx = _regex(words)
    return [m.group(0) for m in rx.finditer(text)] if rx else []


def _b64_texts(line: str) -> list[str]:
    """Each base64 run of `line` that decodes to printable text."""
    out = []
    for m in B64_RUN.finditer(line):
        for skip in range(4):  # the run may start part-way through a quad
            run = m.group(0).rstrip("=")[skip:]
            run = run[: len(run) - (len(run) % 4 == 1)]
            run += "=" * (-len(run) % 4)
            try:
                text = base64.b64decode(run, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError, ValueError):
                continue
            if len(text) >= 4 and all(c.isprintable() or c in "\t\r\n" for c in text):
                out.append(text)
    return out


def _variants(line: str) -> list[str]:
    """`line`, then its URL-unquoted form and its decoded base64 runs when there are any."""
    out = [line]
    if "%" in line:
        unq = urllib.parse.unquote(line)
        if unq != line:
            out.append(unq)
    if len(line) >= 16:
        out += _b64_texts(line)
    return out


_COMMENT = re.compile(r"^\s*(?:#+|//+|/?\*+|>+|--+|;+)?\s*")


def _text_hits(text: str, rxs: list[re.Pattern[str]], lines: list[str] | None = None,
               ) -> list[tuple[int, str]]:
    """(line number, matched text) for `text`: line by line (with the decoded forms),
    then once more with newlines collapsed for a match that spans lines. `lines`
    replaces the split of `text` (the caller has masked some)."""
    lines = text.splitlines() if lines is None else lines
    seen: set[tuple[int, str]] = set()
    hits: list[tuple[int, str]] = []

    def add(n: int, word: str) -> None:
        if (n, word.lower()) not in seen:
            seen.add((n, word.lower()))
            hits.append((n, word))

    for n, line in enumerate(lines, 1):
        for variant in _variants(line):
            for rx in rxs:
                for m in rx.finditer(variant):
                    add(n, m.group(0))
    if len(lines) > 1:
        parts, starts, pos = [], [], 0
        for i, ln in enumerate(lines):
            piece = ln if i == 0 else _COMMENT.sub("", ln)
            starts.append(pos)
            parts.append(piece)
            pos += len(piece) + 1
        joined = " ".join(parts)
        for rx in rxs:
            for m in rx.finditer(joined):
                first = bisect.bisect_right(starts, m.start()) - 1
                last = bisect.bisect_right(starts, max(m.end() - 1, m.start())) - 1
                if last > first:
                    add(first + 1, m.group(0))
    return sorted(hits, key=lambda h: h[0])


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


def _mask_credit(path: str, line: str, credit: str) -> str:
    """`line` with the credit name blanked when it is a credit line; the rest stays."""
    if not credit or not any(path == p and line.startswith(pre) for p, pre in CREDIT_LINES):
        return line
    return re.sub(re.escape(credit), lambda m: "\0" * len(m.group(0)), line, flags=re.I)


# ---- binary and encoded files ------------------------------------------------------

class Findings:
    """What a scan could not check: binaries skipped, and files that failed closed."""

    def __init__(self) -> None:
        self.unchecked: list[str] = []
        self.problems: list[str] = []


def _strings(body: bytes) -> list[str]:
    """Printable ASCII and UTF-16LE runs of a metadata blob (EXIF, XMP)."""
    out = [m.group(0).decode("ascii") for m in re.finditer(rb"[\x20-\x7e\t]{3,}", body)]
    out += [m.group(0).decode("utf-16-le")
            for m in re.finditer(rb"(?:[\x20-\x7e]\x00){3,}", body)]
    return out


def _inflate(data: bytes) -> bytes:
    try:
        return zlib.decompressobj().decompress(data, MAX_MEMBER)
    except zlib.error:
        return b""


def _png_text(data: bytes) -> list[str]:
    out: list[str] = []
    i = 8
    while i + 8 <= len(data):
        size = int.from_bytes(data[i:i + 4], "big")
        kind, body = data[i + 4:i + 8], data[i + 8:i + 8 + size]
        i += 12 + size
        if kind == b"tEXt":
            out += [b.decode("latin-1") for b in body.split(b"\0", 1)]
        elif kind == b"zTXt":
            key, _, rest = body.partition(b"\0")
            out += [key.decode("latin-1"), _inflate(rest[1:]).decode("latin-1")]
        elif kind == b"iTXt":
            key, _, rest = body.partition(b"\0")
            flag, rest = (rest[0] if rest else 0), rest[2:]
            lang, _, rest = rest.partition(b"\0")
            trans, _, text = rest.partition(b"\0")
            text = _inflate(text) if flag else text
            out += [x.decode("utf-8", "replace") for x in (key, lang, trans, text)]
        elif kind == b"eXIf":
            out += _strings(body)
        elif kind == b"IEND":
            break
    return out


def _jpeg_text(data: bytes) -> list[str]:
    out: list[str] = []
    i = 2
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker == 0xDA:
            break
        size = int.from_bytes(data[i + 2:i + 4], "big")
        body = data[i + 4:i + 2 + size]
        i += 2 + size
        if marker == 0xFE or 0xE0 <= marker <= 0xEF:
            out += _strings(body)
    return out


def _webp_text(data: bytes) -> list[str]:
    out: list[str] = []
    i = 12
    while i + 8 <= len(data):
        size = int.from_bytes(data[i + 4:i + 8], "little")
        if data[i:i + 4] in (b"EXIF", b"XMP ", b"ICCP"):
            out += _strings(data[i + 8:i + 8 + size])
        i += 8 + size + (size & 1)
    return out


def _pdf_text(label: str, data: bytes, found: Findings) -> list[str]:
    tools = {t: shutil.which(t) for t in ("pdftotext", "pdfinfo")}
    if not all(tools.values()):
        found.problems.append(
            f"{label}: PDF cannot be checked (pdftotext and pdfinfo are needed; install poppler-utils)")
        return []
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "f.pdf"
        pdf.write_bytes(data)
        for cmd in ([tools["pdftotext"], "-enc", "UTF-8", str(pdf), "-"],
                    [tools["pdfinfo"], str(pdf)],
                    [tools["pdfinfo"], "-meta", str(pdf)]):
            try:
                run = subprocess.run(cmd, capture_output=True, timeout=120)
            except (OSError, subprocess.TimeoutExpired):
                run = None
            if run is None or run.returncode != 0:
                found.problems.append(f"{label}: PDF cannot be checked ({Path(cmd[0]).name} failed)")
                return []
            out.append(run.stdout.decode("utf-8", "replace"))
    return out


def segments(label: str, data: bytes, found: Findings, depth: int = 0,
             ) -> list[tuple[str, str, bool]]:
    """(label, text, is_name) pieces to scan for one file's bytes. `is_name` marks a
    piece that is a member name rather than content."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return [(label, data.decode("utf-16", errors="replace"), False)]
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return [(label, "\n".join(_png_text(data)), False)]
    if data[:2] == b"\xff\xd8":
        return [(label, "\n".join(_jpeg_text(data)), False)]
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return [(label, "\n".join(_webp_text(data)), False)]
    if data[:5] == b"%PDF-":
        return [(label, "\n".join(_pdf_text(label, data, found)), False)]
    if data[:4] == b"PK\x03\x04":
        return _zip_segments(label, data, found, depth)
    if b"\0" in data[:8192]:
        found.unchecked.append(label)
        return []
    return [(label, data.decode("utf-8", errors="replace"), False)]


def _zip_segments(label: str, data: bytes, found: Findings, depth: int,
                  ) -> list[tuple[str, str, bool]]:
    import io

    if depth >= MAX_DEPTH:
        found.problems.append(f"{label}: archive nested too deeply to check")
        return []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, OSError):
        found.unchecked.append(label)
        return []
    if len(infos) > MAX_MEMBERS:
        found.problems.append(f"{label}: archive has too many members to check")
        return []
    out: list[tuple[str, str, bool]] = []
    for info in infos:
        name = f"{label}!{info.filename}"
        out.append((name, info.filename, True))
        if info.is_dir():
            continue
        if info.file_size > MAX_MEMBER:
            found.problems.append(f"{name}: member too large to check")
            continue
        try:
            body = zf.read(info)
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, zlib.error):
            found.problems.append(f"{name}: member cannot be read")
            continue
        out += segments(name, body, found, depth + 1)
    return out


# ---- scanning -----------------------------------------------------------------------

def _rxs(path: str, rx, extra_rx) -> list[re.Pattern[str]]:
    skip = _excluded(path, list(EXTRA_SKIP))
    return [r for r in (rx, None if skip else extra_rx) if r is not None]


def scan_bytes(path: str, data: bytes, rxs: list[re.Pattern[str]], found: Findings,
               allow: set[tuple[str, str]] | frozenset = frozenset(), credit: str = "",
               label: str | None = None) -> list[tuple[str, int, str, str]]:
    """Hits as (label, line_no, word, line) for one file's bytes. `path` keys the allow
    list and the credit lines; `label` (default `path`) is what a hit is named."""
    hits: list[tuple[str, int, str, str]] = []
    for label, text, is_name in segments(label or path, data, found):
        if is_name:
            for m in (m for rx in rxs for m in rx.finditer(text)):
                hits.append((label, 0, m.group(0), text))
            continue
        raw = text.splitlines()
        lines = ["" if (path, ln.strip()) in allow else _mask_credit(path, ln, credit)
                 for ln in raw]
        for n, word in _text_hits(text, rxs, lines):
            hits.append((label, n, word, raw[n - 1]))
    return hits


def scan(root: Path, files: list[str], words: list[str], exclude: list[str],
         allow: set[tuple[str, str]], extra: list[str] | None = None, *,
         credit: str = "", found: Findings | None = None, lists: bool = False,
         ) -> list[tuple[str, int, str, str]]:
    """Hits as (path, line_no, word, line); line_no 0 is a file name or a member name.
    `words` apply to every file, `extra` words to every file except those under
    EXTRA_SKIP. File names are scanned too. `lists` scans LIST_FILES as well (the
    caller then passes the personal and extra words only)."""
    found = found if found is not None else Findings()
    rx = _regex(words)
    extra_rx = _regex(extra or [])
    hits: list[tuple[str, int, str, str]] = []
    if rx is None and extra_rx is None:
        return hits
    for path in files:
        if (path in LIST_FILES and not lists) or _excluded(path, exclude):
            continue
        rxs = _rxs(path, rx, extra_rx)
        hits += [(path, 0, m.group(0), path) for r in rxs for m in r.finditer(path)]
        try:
            data = (root / path).read_bytes()
        except OSError:
            continue
        hits += scan_bytes(path, data, rxs, found, allow, credit)
    return hits


def scan_list_files(root: Path, private: list[str], extra: list[str]) -> list[tuple[str, int, str, str]]:
    """The LIST_FILES against the personal and extra lists (they hold the public words)."""
    present = [p for p in LIST_FILES if (root / p).is_file()]
    return scan(root, present, private, [], _verified_allow_lines(root), extra, lists=True)


def _verified_allow_lines(root: Path) -> set[tuple[str, str]]:
    """Allow-list entries that quote a line really present in a tracked file. Such an entry
    repeats text that is already public, so it is not scanned again; any other entry is."""
    out: set[tuple[str, str]] = set()
    allow_file = "scripts/public-allow.txt"
    for target, line in _read_allow(root / allow_file):
        f = root / target
        if not f.is_file() or ".." in Path(target).parts:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if line in (ln.strip() for ln in text.splitlines()):
            out.add((allow_file, f"{target}::{line}"))
    return out


# ---- commit history -------------------------------------------------------------------

def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True).stdout


def scan_commits(root: Path, rng: str, words: list[str], extra: list[str],
                 exclude: list[str], allow: set[tuple[str, str]], found: Findings,
                 credit: str = "") -> list[tuple[str, int, str, str]]:
    """Hits in the author/committer names and emails, messages, changed file names and
    changed blobs of every commit in the `git log` range `rng`."""
    rx, extra_rx = _regex(words), _regex(extra)
    rxs = [r for r in (rx, extra_rx) if r is not None]
    hits: list[tuple[str, int, str, str]] = []
    if not rxs:
        return hits
    raw = _git(root, "log", "--no-mailmap", "--format=%x1e%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B",
               *shlex.split(rng), "--").decode("utf-8", "replace")
    blobs: set[str] = set()
    for rec in (r for r in raw.split("\x1e") if r.strip()):
        sha, an, ae, cn, ce, msg = rec.split("\x1f", 5)
        tag = f"commit {sha[:10]}"
        for what, text in (("author name", an), ("author email", ae),
                           ("committer name", cn), ("committer email", ce)):
            hits += [(f"{tag} {what}", 0, m.group(0), text)
                     for r in rxs for m in r.finditer(text)]
        hits += [(f"{tag} message", n, w, "") for n, w in _text_hits(msg, rxs)]
        diff = _git(root, "diff-tree", "-r", "-m", "--root", "--no-commit-id", "--raw",
                    "--no-renames", "--no-abbrev", "-z", sha).split(b"\0")
        for meta, name in zip(diff[0::2], diff[1::2]):
            fields = meta.decode().lstrip(":").split()
            new_sha, status = fields[3], fields[4]
            path = name.decode("utf-8", "replace")
            if status.startswith("D") or _excluded(path, exclude):
                continue
            label = f"{path}@{sha[:10]}"
            frxs = _rxs(path, rx, extra_rx)
            hits += [(label, 0, m.group(0), path) for r in frxs for m in r.finditer(path)]
            if new_sha in blobs or new_sha == ZERO_SHA:
                continue
            blobs.add(new_sha)
            hits += scan_bytes(path, _git(root, "cat-file", "blob", new_sha), frxs, found,
                               allow, credit, label=label)
    return hits


# ---- lists and CLI --------------------------------------------------------------------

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


def _report(hits, found: Findings, checked: str) -> int:
    for path, n, _word, _line in hits:
        print(f"{path}:{n}" if n else path)
    if found.unchecked:
        print(f"public check: not text-checked: {len(found.unchecked)} files")
        for path in sorted(found.unchecked):
            print(f"  {path}")
    for problem in found.problems:
        print(f"public check: {problem}")
    if not hits and not found.problems:
        print(f"public check: clean ({checked})")
        return 0
    if hits:
        print(f"public check: {len(hits)} hit(s) in {len({h[0] for h in hits})} file(s)")
    return 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # --also WORD (a word to check this once, e.g. one too common for the list),
    # --skip PATTERN (a path pattern left out this once), --check-commits RANGE and
    # --credit-name NAME; --also and --skip are repeatable
    opts: dict[str, list[str]] = {f: [] for f in
                                  ("--also", "--skip", "--check-commits", "--credit-name")}
    while any(f in argv for f in opts):
        i = min(argv.index(f) for f in opts if f in argv)
        if i + 1 >= len(argv):
            print(f"public check: {argv[i]} needs a value")
            return 2
        opts[argv[i]].append(argv[i + 1])
        del argv[i:i + 2]
    also, skip = opts["--also"], opts["--skip"]
    credit = (opts["--credit-name"] or [env_first("CREDIT_NAME", "")])[-1]
    personal_only = "--personal-only" in argv
    require = "--require-lists" in argv
    argv = [a for a in argv if a not in ("--personal-only", "--require-lists")]
    root = Path(argv[0]) if argv else Path(__file__).resolve().parents[1]
    public = [w.strip() for w in _read_list(root / "scripts/public-words.txt")] + also
    private: list[str] = []
    extra: list[str] = []
    missing = False
    for label, env, default, wanted, dest in (
        ("private", "PRIVATE_WORDS", DEFAULT_PRIVATE, True, private),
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
    words = public + private
    exclude = _read_exclude(root / "scripts/public-exclude.txt") + skip
    allow = _read_allow(root / "scripts/public-allow.txt")
    files = files_in_set(root, exclude)
    found = Findings()
    hits = scan(root, files, words, exclude, allow, extra, credit=credit, found=found)
    hits += scan_list_files(root, private, extra)
    checked = f"{len(files)} files"
    for rng in opts["--check-commits"]:
        try:
            hits += scan_commits(root, rng, words, extra, exclude, allow, found, credit=credit)
        except subprocess.CalledProcessError:
            print(f"public check: cannot read the commit range {rng!r} (failing closed)")
            return 1
        checked += f", commits {rng}"
    return _report(hits, found, checked)


if __name__ == "__main__":
    sys.exit(main())
