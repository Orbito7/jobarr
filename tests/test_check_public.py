"""scripts/check_public.py: the public-files word check."""

from __future__ import annotations

import importlib.util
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


def test_credit_lines_are_allowed_and_no_others(repo, tmp_path, capsys, monkeypatch):
    _lists(tmp_path, monkeypatch, personal="plover\n")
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


def test_default_list_paths_are_neutral():
    for path in (check_public.DEFAULT_PRIVATE, check_public.DEFAULT_EXTRA):
        assert path.startswith("~/.config/jobarr/")
        assert "jobapps" not in path


def test_older_env_name_still_read(tmp_path, monkeypatch):
    for name in ("JOBARR_EXTRA_WORDS", "JOBHUB_EXTRA_WORDS", "JOBHUB_PORTAL_WORDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JOBARR_PORTAL_WORDS", "/x/w.txt")
    assert check_public.env_first("EXTRA_WORDS", "d", check_public.OLDER["EXTRA_WORDS"]) == "/x/w.txt"
