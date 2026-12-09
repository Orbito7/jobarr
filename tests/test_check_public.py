"""scripts/check_public.py: the public-files word check."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "check_public", Path(__file__).resolve().parents[1] / "scripts" / "check_public.py"
)
check_public = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_public)

scan_text = check_public.scan_text
files_in_set = check_public.files_in_set
scan = check_public.scan
main = check_public.main


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A tmp git repo with three files, and no private list unless a test sets one."""
    monkeypatch.delenv("JOBARR_PRIVATE_WORDS", raising=False)
    monkeypatch.delenv("JOBARR_EXTRA_WORDS", raising=False)
    monkeypatch.setenv("JOBHUB_PRIVATE_WORDS", str(tmp_path / "no-private-list.txt"))
    monkeypatch.setenv("JOBARR_EXTRA_WORDS", str(tmp_path / "no-extra-list.txt"))
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    (r / "docs" / "private").mkdir(parents=True)
    (r / "src" / "a.py").write_text("print('hello')\n")
    (r / "docs" / "private" / "n.md").write_text("notes\n")
    (r / "deps.lock").write_text("x\n")
    (r / "scripts").mkdir()
    (r / "scripts" / "public-words.txt").write_text("# words\nzed\n")
    _git(r, "init", "-q")
    _git(r, "add", "-A")
    return r


def test_whole_word_and_case():
    assert scan_text("Ask Jordan. jordanian JORDAN's", ["jordan"]) == ["Jordan", "JORDAN"]


def test_trailing_star_drops_the_right_boundary():
    assert scan_text("JordanResumeAcme jordanian a-jord", ["jord*"]) == ["Jord", "jord", "jord"]
    assert not scan_text("majord", ["jord*"])


def test_leading_star_drops_the_left_boundary():
    assert scan_text("MyJordan x_jordan jordanian", ["*jordan"]) == ["Jordan", "jordan"]


def test_star_on_both_sides_matches_anywhere():
    assert scan_text("majordomo", ["*jord*"]) == ["jord"]


def test_plain_word_is_still_whole_word():
    assert not scan_text("JordanResumeAcme majordomo", ["jordan", "jord"])


def test_word_with_punctuation():
    assert scan_text("mail a.b@example.com now", ["a.b@example.com"])
    assert scan_text("see /srv/data/x", ["/srv/data"])
    assert not scan_text("see /srv/datas", ["/srv/data"])


def test_exclude_patterns(repo):
    files = files_in_set(repo, ["docs/private/", "*.lock"])
    assert "docs/private/n.md" not in files and "deps.lock" not in files
    assert "src/a.py" in files


def test_list_files_are_always_excluded(repo):
    assert "scripts/public-words.txt" not in files_in_set(repo, [])


def test_allow_list_drops_one_exact_line(repo):
    (repo / "src" / "b.py").write_text("zed = 1\nzed = 2\n")
    _git(repo, "add", "-A")
    files = files_in_set(repo, [])
    hits = scan(repo, files, ["zed"], [], {("src/b.py", "zed = 1")})
    assert [(h[0], h[1], h[3]) for h in hits] == [("src/b.py", 2, "zed = 2")]


def test_binary_files_are_skipped(repo):
    (repo / "img.bin").write_bytes(b"\x00\x01 zed \x02")
    _git(repo, "add", "-A")
    assert scan(repo, files_in_set(repo, []), ["zed"], [], set()) == []


def test_missing_private_list_is_said_out_loud(repo, capsys, monkeypatch):
    monkeypatch.setenv("JOBHUB_PRIVATE_WORDS", str(repo / "nope.txt"))
    assert main([str(repo)]) == 0
    out = capsys.readouterr().out
    assert "private word list not found" in out
    assert "public check: clean" in out


def test_private_list_words_are_used(repo, tmp_path, capsys, monkeypatch):
    priv = tmp_path / "private.txt"
    priv.write_text("# private\nhello\n")
    monkeypatch.setenv("JOBHUB_PRIVATE_WORDS", str(priv))
    assert main([str(repo)]) == 1
    assert "src/a.py:1\n" in capsys.readouterr().out


def test_new_list_name_wins_over_the_old_one(repo, tmp_path, capsys, monkeypatch):
    priv = tmp_path / "private.txt"
    priv.write_text("hello\n")
    monkeypatch.setenv("JOBARR_PRIVATE_WORDS", str(priv))
    assert main([str(repo)]) == 1  # JOBHUB_PRIVATE_WORDS (a missing file) is ignored
    assert "src/a.py:1\n" in capsys.readouterr().out


def test_exit_1_and_lists_hits(repo, capsys):
    (repo / "src" / "c.py").write_text("ok\nthe Zed here\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    assert "src/c.py:2\n" in capsys.readouterr().out


def test_exclude_file_allows_trailing_comments(repo, capsys):
    (repo / "src" / "c.py").write_text("zed\n")
    (repo / "scripts" / "public-exclude.txt").write_text("src/c.py   # this part (Task 6)\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 0
    assert "public check: clean" in capsys.readouterr().out


def test_also_and_skip_options(repo, capsys):
    (repo / "src" / "c.py").write_text("a bare qux here\n")
    (repo / "src" / "d.py").write_text("qux\n")
    _git(repo, "add", "-A")
    assert main([str(repo), "--also", "qux"]) == 1
    out = capsys.readouterr().out
    assert "src/c.py:1\n" in out and "src/d.py:1\n" in out
    assert "qux" not in out
    assert main(["--also", "qux", "--skip", "src/c.py", "--skip", "src/d.py", str(repo)]) == 0


def _lists(tmp_path, monkeypatch, personal="", extra=""):
    pe, po = tmp_path / "personal.txt", tmp_path / "extra.txt"
    pe.write_text(personal)
    po.write_text(extra)
    monkeypatch.setenv("JOBHUB_PRIVATE_WORDS", str(pe))
    monkeypatch.setenv("JOBARR_EXTRA_WORDS", str(po))


def test_hit_output_has_no_matched_word(repo, capsys):
    (repo / "src" / "c.py").write_text("the zed here\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    out = capsys.readouterr().out
    assert "src/c.py:1\n" in out and "zed" not in out.lower()
    assert "public check: 1 hit(s) in 1 file(s)" in out


def test_extra_word_in_fixtures_is_not_a_hit(repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch, extra="plover\n")
    (repo / "tests" / "feed" / "fixtures").mkdir(parents=True)
    (repo / "tests" / "feed" / "fixtures" / "j.json").write_text("plover\n")
    (repo / "src" / "p.py").write_text("plover\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    out = capsys.readouterr().out
    assert "src/p.py:1\n" in out and "fixtures" not in out


def test_personal_word_in_fixtures_is_a_hit(repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="plover\n")
    (repo / "tests" / "feed" / "fixtures").mkdir(parents=True)
    (repo / "tests" / "feed" / "fixtures" / "j.json").write_text("plover\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    assert "tests/feed/fixtures/j.json:1\n" in capsys.readouterr().out


def test_personal_only_ignores_extra_words(repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch, extra="plover\n")
    (repo / "src" / "p.py").write_text("plover\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    capsys.readouterr()
    assert main([str(repo), "--personal-only"]) == 0


def test_missing_extra_list_fails_with_require_lists(repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch)
    gone = tmp_path / "gone-extra.txt"
    monkeypatch.setenv("JOBARR_EXTRA_WORDS", str(gone))
    assert main([str(repo)]) == 0
    assert "extra word list not found" in capsys.readouterr().out
    assert main([str(repo), "--require-lists"]) == 1
    assert str(gone) in capsys.readouterr().out


def test_require_lists_with_personal_only_needs_only_the_personal_list(
        repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch)
    monkeypatch.setenv("JOBARR_EXTRA_WORDS", str(tmp_path / "gone-extra.txt"))
    assert main([str(repo), "--personal-only", "--require-lists"]) == 0


def test_credit_name_is_exempt_on_credit_lines_only(repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="plover\nzorblax\n")
    monkeypatch.setenv("JOBARR_CREDIT_NAME", "plover")
    (repo / "LICENSE").write_text("MIT\nCopyright (c) 2026 plover\n")
    (repo / "README.md").write_text("Made by plover\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 0
    capsys.readouterr()
    (repo / "LICENSE").write_text("MIT\nCopyright (c) 2026 plover\nplover again\n")
    (repo / "README.md").write_text("Made by plover\nI am plover\n")
    (repo / "src" / "a.py").write_text("# Made by plover\n# Copyright (c) 1 plover\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    out = capsys.readouterr().out
    assert "LICENSE:3\n" in out and "README.md:2\n" in out
    assert "src/a.py:1\n" in out and "src/a.py:2\n" in out
    assert "LICENSE:2\n" not in out and "README.md:1\n" not in out


def test_rest_of_a_credit_line_is_still_scanned(repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="plover\nzorblax\n")
    (repo / "README.md").write_text("Made by plover and zorblax\n")
    _git(repo, "add", "-A")
    assert main([str(repo), "--credit-name", "plover"]) == 1
    assert "README.md:1\n" in capsys.readouterr().out


def test_no_credit_name_means_no_exemption(repo, tmp_path, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="plover\n")
    monkeypatch.delenv("JOBARR_CREDIT_NAME", raising=False)
    monkeypatch.delenv("JOBHUB_CREDIT_NAME", raising=False)
    (repo / "README.md").write_text("Made by plover\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1


def test_default_list_paths_are_neutral():
    for path in (check_public.DEFAULT_PRIVATE, check_public.DEFAULT_EXTRA):
        assert path.startswith("~/.config/jobarr/")
        assert "jobapps" not in path


def test_older_env_name_still_read(tmp_path, monkeypatch):
    for name in ("JOBARR_EXTRA_WORDS", "JOBHUB_EXTRA_WORDS", "JOBHUB_PORTAL_WORDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JOBARR_PORTAL_WORDS", "/x/w.txt")
    assert check_public.env_first("EXTRA_WORDS", "d", check_public.OLDER["EXTRA_WORDS"]) == "/x/w.txt"


# ---- hardening: matching ----------------------------------------------------------

def test_multi_word_entry_matches_separators():
    for text in ("zorblax quux", "zorblax-quux", "zorblax_quux", "zorblax.quux",
                 "/zorblax/quux", "zorblax%20quux", "Zorblax   \t quux"):
        assert scan_text(text, ["zorblax quux"]), text
    assert not scan_text("zorblaxquux", ["zorblax quux"])
    assert not scan_text("azorblax quux", ["zorblax quux"])


def _one(repo, text, words="zorblax", name="src/w.txt", **kw):
    (repo / name).write_bytes(text if isinstance(text, bytes) else text.encode())
    _git(repo, "add", "-A")
    found = check_public.Findings()
    hits = scan(repo, files_in_set(repo, []), words.split(",") if "," in words else [words],
                [], set(), found=found, **kw)
    return [(h[0], h[1]) for h in hits if h[0].startswith(name)], found


def test_phrase_wrapped_across_lines_maps_to_its_first_line(repo):
    hits, _ = _one(repo, "ok\nthe zorblax\nquux here\n", words="zorblax quux")
    assert hits == [("src/w.txt", 2)]
    hits, _ = _one(repo, "ok\n# the zorblax\n# quux here\n", words="zorblax quux")
    assert hits == [("src/w.txt", 2)]


def test_phone_like_entries_match_formatted_numbers():
    for text in ("5550123456", "555 012 3456", "(555) 012-3456", "555.012.3456",
                 "+1 555-012-3456", "1-555-012-3456"):
        assert scan_text(text, ["5550123456"]), text
    assert not scan_text("15550123456789", ["5550123456"])
    assert not scan_text("55501234", ["5550123456"])
    assert not scan_text("555-0123", ["5550123"][:0] or ["55501234"])
    assert scan_text("555-0123", ["5550123"])  # 7 digits is enough


def test_short_digit_entries_are_not_phone_like():
    assert not scan_text("1 2 3 4 5 6", ["123456"])


def test_url_encoded_and_base64_lines(repo):
    hits, _ = _one(repo, "a\nq=%7Aorblax\n")
    assert hits == [("src/w.txt", 2)]
    import base64
    blob = base64.b64encode(b"hello zorblax world").decode()
    hits, _ = _one(repo, f"a\nb\ntoken: {blob}\n", name="src/x.txt")
    assert hits == [("src/x.txt", 3)]
    noise = base64.b64encode(bytes(range(200, 240))).decode()
    hits, _ = _one(repo, f"{noise}\n", name="src/y.txt")
    assert hits == []


# ---- hardening: binary and encoded files --------------------------------------------

def test_utf16_files_are_decoded(repo):
    for bom, enc in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        hits, _ = _one(repo, bom + "x\nzorblax\n".encode(enc), name="src/u16.txt")
        assert hits == [("src/u16.txt", 2)]


def _png(*chunks):
    import struct
    out = b"\x89PNG\r\n\x1a\n"
    for kind, body in chunks:
        out += struct.pack(">I", len(body)) + kind + body + b"\0\0\0\0"
    return out + struct.pack(">I", 0) + b"IEND\0\0\0\0"


def test_png_text_chunks_are_scanned(repo):
    import zlib
    for chunk in ((b"tEXt", b"Author\0zorblax"),
                  (b"zTXt", b"Comment\0\0" + zlib.compress(b"zorblax")),
                  (b"iTXt", b"Description\0\0\0\0\0zorblax")):
        hits, _ = _one(repo, _png(chunk), name="img.png")
        assert hits and hits[0][0] == "img.png", chunk


def test_jpeg_and_webp_metadata_are_scanned(repo):
    import struct
    app1 = b"Exif\0\0Artist zorblax\0"
    jpeg = b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xda\0\x02"
    hits, _ = _one(repo, jpeg, name="p.jpg")
    assert hits and hits[0][0] == "p.jpg"
    exif = b"Exif\0\0Artist zorblax\0"
    webp = b"RIFF\0\0\0\0WEBPEXIF" + struct.pack("<I", len(exif)) + exif
    hits, _ = _one(repo, webp, name="p.webp")
    assert hits and hits[0][0] == "p.webp"
    hits, found = _one(repo, _png((b"tEXt", b"k\0fine")), name="clean.png")
    assert hits == [] and found.unchecked == []


def _make_pdf(title: str) -> bytes:
    objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
            "<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>", f"<</Title({title})>>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    return out + (f"trailer\n<</Size {len(objs) + 1}/Root 1 0 R/Info 4 0 R>>\n"
                  f"startxref\n{xref}\n%%EOF\n").encode()


_PDF = _make_pdf("zorblax report")


@pytest.mark.skipif(not (shutil.which("pdftotext") and shutil.which("pdfinfo")),
                    reason="poppler not installed")
def test_pdf_metadata_is_scanned(repo):
    hits, found = _one(repo, _PDF, name="d.pdf")
    assert hits and hits[0][0] == "d.pdf" and found.problems == []


def test_pdf_fails_closed_without_the_tools(repo, monkeypatch, capsys):
    monkeypatch.setattr(check_public.shutil, "which", lambda _t: None)
    _, found = _one(repo, _PDF, name="d.pdf")
    assert found.problems and "cannot be checked" in found.problems[0]
    (repo / "scripts" / "public-words.txt").write_text("zorblax\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    assert "PDF cannot be checked" in capsys.readouterr().out


def test_zip_member_names_and_text_members_are_scanned(repo):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", '{"author": "zorblax"}\n')
        z.writestr("zorblax-notes.txt", "fine\n")
        z.writestr("data.bin", b"\0\1\2")
    hits, found = _one(repo, buf.getvalue(), name="a.xpi")
    labels = {h[0] for h in hits}
    assert "a.xpi!manifest.json" in labels and "a.xpi!zorblax-notes.txt" in labels
    assert found.unchecked == ["a.xpi!data.bin"]


def test_other_binaries_are_listed_not_text_checked(repo, capsys):
    (repo / "img.bin").write_bytes(b"\x00\x01 \x02")
    (repo / "o.bin").write_bytes(b"\x00\x01 \x03")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 0
    out = capsys.readouterr().out
    assert "not text-checked: 2 files" in out and "public check: clean" in out


# ---- hardening: names, lists, commits -------------------------------------------------

def test_file_names_are_scanned(repo, capsys, tmp_path, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="zorblax\n")
    (repo / "src" / "zorblax-notes.txt").write_text("fine\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    out = capsys.readouterr().out
    assert "src/zorblax-notes.txt\n" in out and "zorblax" not in out.replace("zorblax-notes", "")


def test_list_files_are_scanned_with_the_private_lists(repo, capsys, tmp_path, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="zorblax\n")
    (repo / "scripts" / "public-allow.txt").write_text("src/a.py::zorblax\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    assert "scripts/public-allow.txt:1\n" in capsys.readouterr().out
    # but the public list's own words are not a hit in the public list
    (repo / "scripts" / "public-allow.txt").write_text("")
    (repo / "scripts" / "public-words.txt").write_text("quuxword\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 0


def test_allow_entry_quoting_a_real_line_is_not_a_hit(repo, capsys, tmp_path, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="zorblax\n")
    (repo / "docs" / "g.md").write_text("a zorblax in the licence text\n")
    (repo / "scripts" / "public-allow.txt").write_text(
        "docs/g.md::a zorblax in the licence text\nsrc/a.py::zorblax made up\n")
    _git(repo, "add", "-A")
    assert main([str(repo)]) == 1
    out = capsys.readouterr().out
    # the entry that quotes a real line is fine; the one that quotes nothing real is a hit
    assert "scripts/public-allow.txt:2\n" in out and "scripts/public-allow.txt:1\n" not in out
    assert "docs/g.md" not in out


def _commit(repo, msg="m", name="Tester", email="t@example.com", date=None):
    env = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
           "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email,
           "PATH": os.environ["PATH"], "HOME": str(repo)}
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", msg], check=True,
                   capture_output=True, env=env)


def test_check_commits_scans_metadata_and_changed_blobs(repo, capsys, tmp_path, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="zorblax\n")
    _commit(repo, "base")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    (repo / "src" / "leak.txt").write_text("zorblax\n")
    _git(repo, "add", "-A")
    _commit(repo, "add file", name="Zorblax Q", email="zorblax@example.com")
    (repo / "src" / "leak.txt").write_text("clean now\n")
    _git(repo, "add", "-A")
    _commit(repo, "remove it\n\nsecond zorblax\nline")
    # the working tree is clean, so only the range scan finds anything
    assert main([str(repo)]) == 0
    capsys.readouterr()
    assert main([str(repo), "--check-commits", f"{base}..HEAD"]) == 1
    out = capsys.readouterr().out
    assert "author name" in out and "author email" in out and "committer name" in out
    assert "message:3" in out
    assert "src/leak.txt@" in out and "zorblax" not in out.replace("zorblax-", "").lower()
    assert main([str(repo), "--check-commits", f"{base}..{base}"]) == 0


def test_check_commits_bad_range_fails_closed(repo, capsys, tmp_path, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="zorblax\n")
    assert main([str(repo), "--check-commits", "nope..HEAD"]) == 1
    assert "failing closed" in capsys.readouterr().out


def test_gitignore_blocks_word_list_copies():
    text = (Path(__file__).resolve().parents[1] / ".gitignore").read_text().split()
    for name in ("private-words.txt", "extra-words.txt", "portal-words.txt"):
        assert name in text


def test_check_commits_lets_the_credit_line_pass_when_the_name_is_set(
        repo, capsys, tmp_path, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="zorblax\n")
    _commit(repo, "base")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    (repo / "README.md").write_text("Made by zorblax\n")
    _git(repo, "add", "-A")
    _commit(repo, "credit")
    monkeypatch.setenv("JOBARR_CREDIT_NAME", "zorblax")
    assert main([str(repo), "--check-commits", f"{base}..HEAD"]) == 0
    capsys.readouterr()
    monkeypatch.delenv("JOBARR_CREDIT_NAME")
    assert main([str(repo), "--check-commits", f"{base}..HEAD"]) == 1
