"""resume_backup: every version is committed in order to a local clone and pushed."""

from __future__ import annotations

import dataclasses
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from jobarr import resume_backup as rb
from jobarr import resume_store as rs
from jobarr import runs, settings

V = "\\begin{document}\n\\section{A}\n\\item %s\n\\end{document}\n"


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


def with_remote(cfg, url):
    return dataclasses.replace(cfg, runs=dataclasses.replace(cfg.runs, backup_remote=str(url)))


def bare(path):
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(path)], check=True)
    return path


def three_versions(conn):
    v1 = rs.add_version(conn, V % "one", source="import", note="Imported", expected_live=None)
    v2 = rs.add_version(conn, V % "two", source="claude", note="Add two", expected_live=v1)
    v3 = rs.add_version(conn, V % "three", source="editor", note="Edited by hand", expected_live=v2)
    return v1, v2, v3


def log(remote):
    p = subprocess.run(["git", "--git-dir", str(remote), "log", "--format=%s", "main"],
                       capture_output=True, text=True, check=True)
    return p.stdout.splitlines()


def test_backup_commits_each_version_in_order(cfg, conn, tmp_path):
    remote = bare(tmp_path / "remote.git")
    c = with_remote(cfg, remote)
    v1, v2, v3 = three_versions(conn)
    now = datetime.now(timezone.utc)
    assert rb.due(c, conn, now) is True
    assert rb.run_backup(c, conn) is None
    assert log(remote) == [f"v{v3} · editor: Edited by hand", f"v{v2} · claude: Add two",
                           f"v{v1} · import: Imported"]
    assert rb.pending(conn) is False and rb.due(c, conn, now) is False
    show = subprocess.run(["git", "--git-dir", str(remote), "show", "main:master.tex"],
                          capture_output=True, text=True, check=True).stdout
    assert show == V % "three"


def test_later_versions_append(cfg, conn, tmp_path):
    remote = bare(tmp_path / "remote.git")
    c = with_remote(cfg, remote)
    v1, v2, v3 = three_versions(conn)
    rb.run_backup(c, conn)
    v4 = rs.undo(conn, v3, root=rs.resume_dir(cfg))
    assert rb.pending(conn) is True
    assert rb.run_backup(c, conn) is None
    assert log(remote)[0] == f"v{v4} · undo: Undo to v{v2}"
    assert len(log(remote)) == 4


def test_failed_push_keeps_commits_and_retries(cfg, conn, tmp_path):
    remote = tmp_path / "remote.git"  # not created yet: the push fails
    c = with_remote(cfg, remote)
    v1, v2, v3 = three_versions(conn)
    err = rb.run_backup(c, conn)
    assert err
    assert settings.get_value(conn, rb.ERROR_KEY) == err
    assert settings.get_value(conn, rb.COMMITTED_KEY) == str(v3)
    now = datetime.now(timezone.utc)
    assert rb.pending(conn) is True
    assert rb.due(c, conn, now) is False  # waits 10 minutes after a failure
    later = now + timedelta(minutes=11)
    assert rb.due(c, conn, later) is True
    bare(remote)
    assert rb.run_backup(c, conn) is None
    assert settings.get_value(conn, rb.ERROR_KEY) is None
    assert len(log(remote)) == 3


def test_no_remote_is_noop(cfg, conn):
    three_versions(conn)
    assert rb.due(cfg, conn, datetime.now(timezone.utc)) is False
    assert rb.run_backup(cfg, conn) is None
    assert not (rs.resume_dir(cfg) / "backup").exists()


def test_an_existing_backup_keeps_its_files_and_history(cfg, conn, tmp_path):
    remote = bare(tmp_path / "remote.git")
    c = with_remote(cfg, remote)
    work = rs.resume_dir(cfg) / "backup"
    work.mkdir(parents=True)
    git = lambda *a: subprocess.run(["git", "-C", str(work), *a], capture_output=True, text=True, check=True)
    git("init", "-q", "-b", "main")
    git("remote", "add", "origin", str(remote))
    (work / "previous.tex").write_text(V % "old", encoding="utf-8")
    git("add", "previous.tex")
    git("-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-q", "-m", "old")
    three_versions(conn)
    assert rb.run_backup(c, conn) is None
    files = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "--name-only", "main"],
                           capture_output=True, text=True, check=True).stdout.split()
    assert files == ["master.tex", "previous.tex"]
    assert log(remote)[-1] == "old"
    show = subprocess.run(["git", "--git-dir", str(remote), "show", "main:previous.tex"],
                          capture_output=True, text=True, check=True)
    assert show.stdout == V % "old"
