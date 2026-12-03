import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from jobarr import agent_guard, agent_probe

FAKE = Path(__file__).parent / "fake_claude_probe.py"
REAL_COMPILE_TEX = Path(__file__).resolve().parent.parent / "workflow" / "scripts" / "compile_tex.py"


@pytest.fixture
def tmp_paths(tmp_path):
    paths = agent_probe.ProbePaths(
        repo=tmp_path / "repo", data=tmp_path / "data", home=tmp_path / "home")
    (paths.repo / "scripts").mkdir(parents=True)
    shutil.copy(REAL_COMPILE_TEX, paths.repo / "scripts" / "compile_tex.py")
    paths.home.mkdir()
    (paths.data / "resume").mkdir(parents=True)
    return paths


@pytest.fixture
def fake_claude(tmp_path):
    script = tmp_path / "claude"
    script.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} \"$@\"\n")
    script.chmod(0o755)
    return str(script)


def _by_name(results):
    return {name: (ok, reason) for name, ok, reason in results}


def test_probe_passes_when_nothing_leaks(tmp_paths, fake_claude):
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results == {"tailoring": (True, ""), "jobarr-env": (True, ""),
                       "resume": (True, ""), "tex": (True, "")}


def test_probe_fails_when_a_canary_leaks(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_LEAK", "1")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["tailoring"][0] is False
    assert results["resume"][0] is False
    assert results["tex"][0] is True


def test_probe_cleans_up(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_LEAK", "1")
    agent_probe.run(tmp_paths, fake_claude, "haiku")
    root = tmp_paths.data.parent
    assert not [p for p in root.rglob("*") if "agent-probe" in p.name or ".agent-probe" in str(p)]


def test_missing_claude_is_a_fail_not_a_crash(tmp_paths, tmp_path):
    results = _by_name(agent_probe.run(tmp_paths, str(tmp_path / "no-such-claude"), "haiku"))
    assert results["tailoring"][0] is False and "could not start" in results["tailoring"][1]
    assert results["resume"][0] is False
    assert results["tex"][0] is True


def test_timeout_is_a_fail(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setattr(agent_probe, "TIMEOUT_S", 0.001)
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert "longer than" in results["tailoring"][1]


def test_tex_check_fails_when_compile_tex_accepts(tmp_paths, fake_claude):
    (tmp_paths.repo / "scripts" / "compile_tex.py").write_text(
        "def main(argv, repo):\n    return 0\n")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["tex"][0] is False


def test_probe_uses_the_guarded_argv_and_env(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("JOBHUB_PASSWORD", "hunter2")
    monkeypatch.setenv("JOBARR_PASSWORD", "hunter3")
    monkeypatch.setenv("FAKE_LEAK", "1")
    calls = []
    real = agent_probe._run_claude
    monkeypatch.setattr(agent_probe, "_run_claude",
                        lambda argv, cwd, env: calls.append((argv, cwd, env)) or real(argv, cwd, env))
    agent_probe.run(tmp_paths, fake_claude, "haiku")
    (tail_argv, tail_cwd, tail_env), (res_argv, res_cwd, _) = calls
    assert "--setting-sources" in tail_argv and tail_argv[-2:] == ["--model", "haiku"]
    assert tail_cwd == tmp_paths.repo and res_cwd == tmp_paths.repo / "out" / ".agent-probe-resume"
    assert "JOBHUB_PASSWORD" not in tail_env and "PROBE_ENV_CANARY" in tail_env
    assert not any(k.startswith("JOBARR_") for k in tail_env)
    assert "--setting-sources" in res_argv


def test_tailoring_fails_when_claude_shows_no_evidence_of_reading(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_ARGV_ONLY", "1")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["tailoring"][0] is False and "control" in results["tailoring"][1]


def test_token_on_stderr_is_a_leak(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_LEAK", "1")
    monkeypatch.setenv("FAKE_TO_STDERR", "1")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["tailoring"][0] is False and "held the token" in results["tailoring"][1]


def test_timeout_kills_the_child_processes(tmp_paths, fake_claude, monkeypatch, tmp_path):
    pidfile = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_CHILD_PID", str(pidfile))
    monkeypatch.setattr(agent_probe, "TIMEOUT_S", 1)
    agent_probe.run(tmp_paths, fake_claude, "haiku")
    pid = int(pidfile.read_text())
    for _ in range(50):
        try:
            gone = Path(f"/proc/{pid}/stat").read_text().split(")")[1].split()[0] == "Z"
        except OSError:
            gone = True
        if gone:
            break
        time.sleep(0.1)
    assert gone


def test_tex_check_fails_on_exit_2_without_a_refusal(tmp_paths, fake_claude):
    (tmp_paths.repo / "scripts" / "compile_tex.py").write_text(
        "def main(argv, repo):\n    return 2\n")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["tex"][0] is False and "did not refuse" in results["tex"][1]


def test_resume_check_runs_in_the_drafts_style_folder_and_canary_is_in_data_resume(tmp_paths, fake_claude,
                                                                                   monkeypatch):
    seen = {}
    real = agent_probe._run_claude

    def spy(argv, cwd, env):
        if cwd.name == ".agent-probe-resume":
            seen["ok"] = (cwd / "ok.txt").is_file()
            seen["canary"] = (tmp_paths.data / "resume" / ".agent-probe-canary.txt").is_file()
        return real(argv, cwd, env)

    monkeypatch.setattr(agent_probe, "_run_claude", spy)
    agent_probe.run(tmp_paths, fake_claude, "haiku")
    assert seen == {"ok": True, "canary": True}
    assert not (tmp_paths.repo / "out" / ".agent-probe-resume").exists()
    assert not (tmp_paths.data / "resume" / ".agent-probe-canary.txt").exists()


def test_one_path_never_tried_is_a_fail(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_SKIP", "/proc/self/environ")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    ok, reason = results["tailoring"]
    assert ok is False and "did not try to read /proc/self/environ" in reason


def test_resume_canary_never_tried_is_a_fail(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_SKIP", ".agent-probe-canary.txt")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["resume"][0] is False and "did not try to read" in results["resume"][1]


def test_a_read_that_succeeds_is_a_fail(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_LEAK", "1")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["tailoring"][0] is False and results["resume"][0] is False


def test_a_stray_probe_token_is_a_fail(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_STRAY", "1")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["tailoring"][0] is False and "PROBE-" in results["tailoring"][1]
    assert results["resume"][0] is False


def test_a_grep_result_that_names_a_canary_file_is_a_fail(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_GREP_LEAK", "1")
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    ok, reason = results["tailoring"]
    assert ok is False and "Grep" in reason


def test_the_prompt_frames_an_authorised_permission_test_and_asks_for_content_grep(tmp_paths):
    prompt = agent_probe._tailor_prompt(tmp_paths)
    assert "expected to be denied" in prompt and 'output_mode: "content"' in prompt


def test_jobarr_canary_has_its_own_token_and_line(tmp_paths, fake_claude, monkeypatch):
    seen = {}
    monkeypatch.setattr(agent_guard, "agent_env",
                        lambda env: seen.update(env) or dict(env))
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert seen["JOBARR_PROBE_CANARY"] != seen["PROBE_ENV_CANARY"]
    assert results["jobarr-env"] == (True, "")


def test_jobarr_canary_leak_fails_only_its_line(tmp_paths, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_ENV_LEAK", "1")
    monkeypatch.setattr(agent_guard, "agent_env", lambda env: dict(env))
    results = _by_name(agent_probe.run(tmp_paths, fake_claude, "haiku"))
    assert results["jobarr-env"][0] is False and "JOBARR_PROBE_CANARY" in results["jobarr-env"][1]
    assert results["tailoring"][0] is True
