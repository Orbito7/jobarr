import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SETUP = REPO / "scripts" / "setup.sh"


def run(root, password="pw", cwd="/", stdin_text=None, path=None, root_arg=None, **env):
    root = Path(root)
    if not (root / "deploy" / "examples").exists():
        (root / "deploy").mkdir(parents=True, exist_ok=True)
        shutil.copytree(REPO / "deploy" / "examples", root / "deploy" / "examples")
    e = {k: v for k, v in os.environ.items() if not k.startswith(("JOBARR_", "JOBHUB_"))}
    e["JOBARR_SETUP_ROOT"] = root_arg if root_arg is not None else str(root)
    if password:
        e["JOBARR_SETUP_PASSWORD"] = password
    if path is not None:
        e["PATH"] = path
    e.update(env)
    kw = {"input": stdin_text} if stdin_text is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run([shutil.which("bash"), str(SETUP)], env=e, capture_output=True,
                          text=True, cwd=cwd, **kw)


def stub_dir(tmp_path, failing, real=()):
    d = tmp_path / "stubs"
    d.mkdir()
    for name in failing:
        f = d / name
        f.write_text("#!/bin/sh\necho stub failure >&2\nexit 1\n")
        f.chmod(0o755)
    for name in real:
        (d / name).symlink_to(shutil.which(name))
    return d


TOOLS = ("id", "mktemp", "chmod", "mv", "rm", "mkdir", "cp", "head", "tr", "dirname", "cat")
PATH_KEYS = ("JOBARR_DATA_DIR", "JOBARR_CONFIG_DIR", "JOBARR_OUT_DIR",
             "JOBARR_JOBS_DIR", "JOBARR_CLAUDE_HOME", "JOBARR_LOGS_DIR", "JOBARR_SECRETS_DIR")


def test_writes_env_and_folders(tmp_path):
    r = run(tmp_path, "pa$s #1 word")
    env = (tmp_path / ".env").read_text()
    assert r.returncode == 0, r.stderr
    assert "JOBARR_PASSWORD='pa$s #1 word'" in env
    assert re.search(r"^JOBARR_SECRET=[0-9a-f]{64}$", env, re.M)
    assert f"PUID={os.getuid()}" in env and f"PGID={os.getgid()}" in env
    assert re.search(r"^TZ=\S+$", env, re.M)
    assert f"JOBARR_DATA_DIR='{tmp_path}/data/data'" in env
    assert f"JOBARR_CONFIG_DIR='{tmp_path}/data/config'" in env
    assert f"JOBARR_OUT_DIR='{tmp_path}/data/workspace/out'" in env
    assert f"JOBARR_JOBS_DIR='{tmp_path}/data/workspace/jobs'" in env
    assert f"JOBARR_CLAUDE_HOME='{tmp_path}/data/claude-home'" in env
    assert f"JOBARR_LOGS_DIR='{tmp_path}/data/logs'" in env
    assert f"JOBARR_SECRETS_DIR='{tmp_path}/data/secrets'" in env
    assert stat.S_IMODE((tmp_path / "data/secrets").stat().st_mode) == 0o700
    assert "JOBARR_EXTENSION_KEY" not in env
    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600
    for d in ("data", "config", "workspace/out", "workspace/jobs/inbox", "claude-home", "logs"):
        assert (tmp_path / "data" / d).is_dir()
    for f in ("filters", "companies", "settings"):
        assert (tmp_path / f"data/config/{f}.yml").is_file()
    assert "Open http://localhost:5050" in r.stdout


def test_second_run_changes_nothing(tmp_path):
    run(tmp_path)
    before = (tmp_path / ".env").read_text()
    (tmp_path / "data/config/filters.yml").write_text("mine: true\n")
    r = run(tmp_path, "other")
    assert (tmp_path / ".env").read_text() == before
    assert (tmp_path / "data/config/filters.yml").read_text() == "mine: true\n"
    assert ".env already exists; leaving it alone" in r.stdout


def test_existing_env_still_creates_missing_folders(tmp_path):
    (tmp_path / ".env").write_text("X=1\n")
    r = run(tmp_path)
    assert r.returncode == 0
    assert (tmp_path / ".env").read_text() == "X=1\n"
    assert (tmp_path / "data/workspace/jobs/inbox").is_dir()
    assert (tmp_path / "data/config/settings.yml").is_file()


def test_refuses_a_single_quote(tmp_path):
    r = run(tmp_path, "it's")
    assert r.returncode != 0 and not (tmp_path / ".env").exists()
    assert "The password can't contain a single quote." in r.stderr + r.stdout


def test_refuses_an_empty_password(tmp_path):
    r = run(tmp_path, "")
    assert r.returncode != 0 and not (tmp_path / ".env").exists()


def test_never_prints_password_or_secret(tmp_path):
    r = run(tmp_path, "hunter2-unique")
    secret = re.search(r"^JOBARR_SECRET=(\w+)$", (tmp_path / ".env").read_text(), re.M).group(1)
    out = r.stdout + r.stderr
    assert "hunter2-unique" not in out and secret not in out
    bad = run(tmp_path / "b", "it's-unique")
    assert "it's-unique" not in bad.stdout + bad.stderr


def password_line(root):
    return next(l for l in (Path(root) / ".env").read_text().splitlines()
                if l.startswith("JOBARR_PASSWORD="))


def test_env_values_survive_compose_style_parsing(tmp_path):
    for n, pw in enumerate(["a$b #c", "  lead and trail  ", "back\\slash", '"double"']):
        root = tmp_path / str(n)
        r = run(root, pw)
        assert r.returncode == 0, r.stderr
        rhs = password_line(root).split("=", 1)[1]
        assert rhs[0] == "'" and rhs[-1] == "'"
        assert rhs[1:-1] == pw


def test_secret_falls_back_to_openssl_when_python3_fails(tmp_path):
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed on this machine")
    (tmp_path / "x").mkdir()
    d = stub_dir(tmp_path / "x", ["python3"])
    r = run(tmp_path / "root", path=f"{d}:{os.environ['PATH']}")
    assert r.returncode == 0, r.stderr
    assert re.search(r"^JOBARR_SECRET=[0-9a-f]{64}$", (tmp_path / "root/.env").read_text(), re.M)


def test_no_secret_generator_is_a_clean_failure(tmp_path):
    (tmp_path / "x").mkdir()
    d = stub_dir(tmp_path / "x", ["python3", "openssl"], TOOLS)
    r = run(tmp_path / "root", path=str(d))
    assert r.returncode != 0
    assert "Could not generate a secret." in r.stderr
    assert not (tmp_path / "root/.env").exists()
    assert [p.name for p in (tmp_path / "root").iterdir() if p.name.startswith(".env")] == []


def test_neither_generator_present(tmp_path):
    (tmp_path / "x").mkdir()
    d = stub_dir(tmp_path / "x", [], TOOLS)
    r = run(tmp_path / "root", path=str(d))
    assert r.returncode != 0
    assert "Could not generate a secret." in r.stderr
    assert not (tmp_path / "root/.env").exists()


def test_root_with_a_space(tmp_path):
    root = tmp_path / "First Last"
    r = run(root)
    assert r.returncode == 0, r.stderr
    env = (root / ".env").read_text()
    for k in PATH_KEYS:
        assert re.search(rf"^{k}='{re.escape(str(root))}/data/[^']+'$", env, re.M), k
    assert (root / "data/workspace/jobs/inbox").is_dir()


def test_relative_root_gives_absolute_paths(tmp_path):
    (tmp_path / "work").mkdir()
    root = tmp_path / "work" / "rel"
    r = run(root, cwd=tmp_path / "work", root_arg="rel")
    assert r.returncode == 0, r.stderr
    env = (root / ".env").read_text()
    for k in PATH_KEYS:
        assert re.search(rf"^{k}='/[^']+'$", env, re.M), k
    assert f"JOBARR_OUT_DIR='{root}/data/workspace/out'" in env


def test_root_with_a_single_quote_is_refused(tmp_path):
    root = tmp_path / "it's"
    r = run(root)
    assert r.returncode != 0
    assert "The folder path can't contain a single quote." in r.stderr
    assert not (root / ".env").exists()


def test_password_whitespace_kept_from_stdin(tmp_path):
    r = run(tmp_path, password="", stdin_text="  sp\\ace \n")
    assert r.returncode == 0, r.stderr
    assert password_line(tmp_path) == "JOBARR_PASSWORD='  sp\\ace '"


def test_password_with_a_newline_is_refused(tmp_path):
    r = run(tmp_path, "line1\nline2")
    assert r.returncode != 0
    assert "The password can't contain a line break." in r.stderr
    assert "line1" not in r.stdout + r.stderr
    assert not (tmp_path / ".env").exists()


def test_no_temp_file_left_after_success(tmp_path):
    r = run(tmp_path)
    assert r.returncode == 0
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".env")) == [".env"]


def test_refuses_to_run_as_root(tmp_path):
    (tmp_path / "x").mkdir()
    d = tmp_path / "x" / "stubs"
    d.mkdir()
    (d / "id").write_text("#!/bin/sh\necho 0\n")
    (d / "id").chmod(0o755)
    root = tmp_path / "root"
    r = run(root, path=f"{d}:{os.environ['PATH']}")
    assert r.returncode != 0
    assert ("Run this as your normal user, not root. "
            "The containers run as the user who runs setup.") in r.stderr
    assert sorted(p.name for p in root.iterdir()) == ["deploy"]
    assert not (root / ".env").exists() and not (root / "data").exists()


def tz_of(root):
    return re.search(r"^TZ=(\S+)$", (Path(root) / ".env").read_text(), re.M).group(1)


def test_timezone_from_localtime_symlink(tmp_path):
    link = tmp_path / "localtime"
    link.symlink_to("/var/db/timezone/zoneinfo/America/Los_Angeles")
    r = run(tmp_path / "root", JOBARR_SETUP_TZ_FILE=str(tmp_path / "nope"),
            JOBARR_SETUP_LOCALTIME=str(link))
    assert r.returncode == 0, r.stderr
    assert tz_of(tmp_path / "root") == "America/Los_Angeles"


def test_timezone_defaults_to_utc_with_neither(tmp_path):
    r = run(tmp_path / "root", JOBARR_SETUP_TZ_FILE=str(tmp_path / "nope"),
            JOBARR_SETUP_LOCALTIME=str(tmp_path / "nope2"))
    assert r.returncode == 0, r.stderr
    assert tz_of(tmp_path / "root") == "UTC"


def test_timezone_file_wins_over_symlink(tmp_path):
    link = tmp_path / "localtime"
    link.symlink_to("/usr/share/zoneinfo/America/Los_Angeles")
    tzf = tmp_path / "timezone"
    tzf.write_text("Europe/Berlin\n")
    r = run(tmp_path / "root", JOBARR_SETUP_TZ_FILE=str(tzf), JOBARR_SETUP_LOCALTIME=str(link))
    assert r.returncode == 0, r.stderr
    assert tz_of(tmp_path / "root") == "Europe/Berlin"


def test_old_setup_hooks_and_a_note_about_old_names(tmp_path):
    # The old JOBHUB_SETUP_* hooks still work, and .env says the old names still work.
    root = tmp_path / "root"
    (root / "deploy").mkdir(parents=True)
    shutil.copytree(REPO / "deploy" / "examples", root / "deploy" / "examples")
    r = run(root, password=None, JOBARR_SETUP_ROOT="", JOBHUB_SETUP_ROOT=str(root),
            JOBHUB_SETUP_PASSWORD="pw")
    assert r.returncode == 0, r.stderr
    env = (root / ".env").read_text()
    assert "JOBARR_PASSWORD='pw'" in env
    assert "# The old JOBHUB_ names still work" in env
    assert not re.search(r"^JOBHUB_", env, re.M)
