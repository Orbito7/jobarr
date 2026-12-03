from __future__ import annotations

import logging

from jobarr import paths


def test_existing_legacy_db_is_used_and_nothing_is_created(tmp_path):
    (tmp_path / "jobhub.db").write_bytes(b"x")
    got = paths.resolve_db(str(tmp_path / "jobarr.db"), ("jobhub.db",))
    assert got == str(tmp_path / "jobhub.db") and not (tmp_path / "jobarr.db").exists()


def test_new_install_gets_the_new_name(tmp_path):
    got = paths.resolve_db(str(tmp_path / "jobarr.db"), ("jobhub.db",))
    assert got == str(tmp_path / "jobarr.db")
    assert list(tmp_path.iterdir()) == []


def test_explicit_existing_path_wins(tmp_path):
    (tmp_path / "jobarr.db").write_bytes(b"new")
    (tmp_path / "jobhub.db").write_bytes(b"old")
    assert paths.resolve_db(str(tmp_path / "jobarr.db"), ("jobhub.db",)) == str(tmp_path / "jobarr.db")


def test_an_explicit_old_name_that_exists_is_returned_unchanged(tmp_path):
    (tmp_path / "jobwatch.db").write_bytes(b"x")
    (tmp_path / "jobs.db").write_bytes(b"y")
    assert paths.resolve_db(str(tmp_path / "jobwatch.db"), ("jobwatch.db",)) == str(tmp_path / "jobwatch.db")


def test_first_existing_legacy_name_wins(tmp_path):
    (tmp_path / "b.db").write_bytes(b"x")
    (tmp_path / "c.db").write_bytes(b"x")
    assert paths.resolve_db(str(tmp_path / "new.db"), ("a.db", "b.db", "c.db")) == str(tmp_path / "b.db")


def test_a_legacy_file_in_another_folder_is_ignored(tmp_path):
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "jobhub.db").write_bytes(b"x")
    (tmp_path / "data").mkdir()
    assert paths.resolve_db(str(tmp_path / "data" / "jobarr.db"), ("jobhub.db",)) == str(tmp_path / "data" / "jobarr.db")


def test_a_bare_file_name_looks_in_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "jobwatch.db").write_bytes(b"x")
    assert paths.resolve_db("jobs.db", ("jobwatch.db",)) == "jobwatch.db"
    assert paths.resolve_db("other.db", ("none.db",)) == "other.db"


def test_both_files_log_one_warning_naming_both_and_the_one_in_use(tmp_path, caplog):
    (tmp_path / "jobarr.db").write_bytes(b"new")
    (tmp_path / "jobhub.db").write_bytes(b"old")
    with caplog.at_level(logging.WARNING, logger="jobarr.paths"):
        for _ in range(3):
            got = paths.resolve_db(str(tmp_path / "jobarr.db"), ("jobhub.db",))
    assert got == str(tmp_path / "jobarr.db")
    [rec] = caplog.records
    msg = rec.getMessage()
    assert str(tmp_path / "jobarr.db") in msg and str(tmp_path / "jobhub.db") in msg
    assert f"uses {tmp_path / 'jobarr.db'}" in msg


def test_one_file_or_the_same_file_logs_nothing(tmp_path, caplog):
    (tmp_path / "jobwatch.db").write_bytes(b"x")
    with caplog.at_level(logging.WARNING, logger="jobarr.paths"):
        paths.resolve_db(str(tmp_path / "jobwatch.db"), ("jobwatch.db",))
        paths.resolve_db(str(tmp_path / "jobs.db"), ("jobwatch.db",))
    assert not caplog.records
