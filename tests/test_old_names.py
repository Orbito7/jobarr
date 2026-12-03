"""The old package names (jobhub, jobwatch) stay importable and runnable, and give the very
same module objects as the new ones."""
import os
import subprocess
import sys
import textwrap

import pytest


def test_old_import_is_the_same_module():
    import jobhub.plugin_api as old, jobarr.plugin_api as new
    assert old is new and old.PluginError is new.PluginError


def test_old_feed_import_is_the_same_module():
    import jobwatch.db as old, jobarr.feed.db as new
    assert old is new


def test_old_feed_import_is_the_same_module_at_depth():
    # a fresh process, so no earlier import hides a second copy of the module
    code = textwrap.dedent('''
        import jobwatch.poller as old
        import jobarr.feed.poller as new
        assert old is new and old.db is new.db
    ''')
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_aliasing_leaves_the_real_spec_alone():
    import jobhub.worker as old
    import jobarr.worker as new
    assert old.__spec__.name == "jobarr.worker" and new.__spec__.name == "jobarr.worker"


def _safe_env(tmp_path):
    # Built from scratch: no developer setting can point the worker at a real config.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JOBARR_", "JOBHUB_", "JOBWATCH_"))}
    missing = str(tmp_path / "missing.yml")
    env.update(JOBARR_CONFIG=missing, JOBHUB_CONFIG=missing,
               JOBARR_CLAUDE_BIN="/bin/false", JOBHUB_CLAUDE_BIN="/bin/false")
    return env


@pytest.mark.parametrize("mod", ["jobhub.worker", "jobarr.worker"])
def test_worker_entry_points_agree(mod, tmp_path):
    r = subprocess.run([sys.executable, "-m", mod], env=_safe_env(tmp_path),
                       capture_output=True, text=True, timeout=30)
    out = r.stdout + r.stderr
    assert r.returncode != 0 and "FileNotFoundError" in out and "missing.yml" in out


@pytest.mark.parametrize("mod", ["jobhub.resume", "jobarr.resume"])
def test_dash_m_through_the_alias(mod, tmp_path):
    # a harmless module: with no arguments it prints its usage and exits
    r = subprocess.run([sys.executable, "-m", mod], env=_safe_env(tmp_path),
                       capture_output=True, text=True, timeout=30)
    assert "No code object" not in r.stderr and r.returncode in (0, 1, 2)


def test_worker_imports_without_the_feed_requests_or_flask():
    code = textwrap.dedent('''
        import sys
        for name in ("jobarr.feed", "requests", "flask"):
            sys.modules[name] = None
        import jobarr.worker
        loaded = [m for m, v in sys.modules.items() if v is not None]
        assert "jobarr.worker" in loaded
        assert not [m for m in loaded if m.startswith("jobarr.feed")], loaded
    ''')
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_jobwatch_cli_still_runs():
    r = subprocess.run([sys.executable, "-m", "jobwatch", "--help"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "poll" in r.stdout


def test_jobarr_feed_cli_runs():
    r = subprocess.run([sys.executable, "-m", "jobarr.feed", "--help"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "poll" in r.stdout
