from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jobarr import applications, checks, profile, resume_store, resume_tex, runs, settings, setup_state, worker
from tests.conftest import JORDAN, with_adapter
from tests.resume_fakes import SAMPLE_FOOTER_ALIAS

FAKE = str(Path(__file__).parent / "fake_claude.py")
MASTER = (Path(__file__).parent / "fixtures" / "master.tex").read_text(encoding="utf-8")
# What staging writes for the saved Profile with the footer off: header filled, footer line dropped.
STAGED = resume_tex.fill(MASTER, profile.render_header(JORDAN), False)


@pytest.fixture(autouse=True)
def _profile(with_profile):
    """Queuing and running need a saved Profile."""


@pytest.fixture(autouse=True)
def _live_master(cfg):
    """Every run needs a live master resume in jobhub."""
    c = runs.connect(cfg.runs.runs_db)
    try:
        resume_store.add_version(c, MASTER, source="import", note="", expected_live=None)
    finally:
        c.close()


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


def _rows(cfg):
    c = runs.connect(cfg.runs.runs_db)
    try:
        return applications.list_apps(c)
    finally:
        c.close()


def _claim(conn, kind="apply", name="acme", **kw):
    runs.create_run(conn, kind=kind, inbox_relpath=f"jobs/inbox/{name}.txt",
                    company="Acme", title="Eng", **kw)
    return runs.claim_next(conn)


def _go(cfg, conn, run, mode, monkeypatch, timeout_s=30):
    monkeypatch.setenv("FAKE_MODE", mode)
    return worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=timeout_s)


def test_build_command_apply_force():
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 1}
    argv = worker.build_command(run, "claude")
    assert argv[:3] == ["claude", "-p", "/apply-auto jobs/inbox/a.txt out/a force"]
    assert "--disallowedTools" in argv
    run["force"] = 0
    assert worker.build_command(run, "claude")[2] == "/apply-auto jobs/inbox/a.txt out/a"


def test_build_command_revise():
    run = {"kind": "revise", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
    argv = worker.build_command(run, "claude")
    assert argv[2] == "/apply-revise out/a"
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert argv[argv.index("--disallowedTools") + 1] == worker.disallowed_tools()


def test_build_command_denies_reads_outside_the_repo():
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
    argv = worker.build_command(run, "claude")
    denied = argv[argv.index("--disallowedTools") + 1]
    assert "Read(//data/**)" in denied and "Read(//home/**)" in denied
    assert argv[argv.index("--setting-sources") + 1] == "project"


def test_run_does_not_pass_jobhub_values_to_claude(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("JOBHUB_PRIVATE_WEBHOOK", "secret")
    env_out = tmp_path / "env.txt"
    monkeypatch.setenv("FAKE_ENV_OUT", str(env_out))
    _go(cfg, conn, _claim(conn), "done", monkeypatch)
    keys = env_out.read_text().split()
    assert "PATH" in keys and "JOBHUB_PRIVATE_WEBHOOK" not in keys


def test_build_command_model():
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
    argv = worker.build_command(run, "claude", model="sonnet")
    assert argv[argv.index("--model") + 1] == "sonnet"
    # empty: the account's default model
    assert "--model" not in worker.build_command(run, "claude", model="")


def _rules(argv, flag):
    # Claude Code splits on spaces/commas outside parentheses only.
    import re
    return re.findall(r"[^\s(]+(?:\([^)]*\))?", argv[argv.index(flag) + 1])


def test_build_command_denies_writes_to_protected_paths():
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
    denied = _rules(worker.build_command(run, "claude"), "--disallowedTools")
    assert {"WebFetch", "WebSearch"} <= set(denied)
    for path in ("./resume/**", "./prompts/**", "./.claude/**",
                 "./scripts/**", "./tests/**", "./docs/**", "./jobs/**", "./.git/**",
                 "./AGENTS.md", "./CLAUDE.md", "./README.md", "./.gitignore"):
        assert f"Edit({path})" in denied and f"Write({path})" in denied
    for cmd in ("rm", "rmdir", "mv", "sed", "touch"):
        assert f"Bash({cmd}:*)" in denied


def test_build_command_allows_no_cp():
    run = {"kind": "revise", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
    allowed = _rules(worker.build_command(run, "claude"), "--allowedTools")
    assert not [r for r in allowed if r.startswith("Bash(cp")]
    for tool in ("Bash(python3 scripts/compile_tex.py:*)", "Bash(pdfinfo:*)", "Bash(mkdir:*)", "Read", "Write", "Edit"):
        assert tool in allowed


def test_build_command_allows_no_pdftotext():
    # pdftotext <pdf> <file> writes to any path, which would sidestep the Edit rules
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
    allowed = _rules(worker.build_command(run, "claude"), "--allowedTools")
    assert not [r for r in allowed if r.startswith("Bash(pdftotext")]


def test_build_command_allows_no_direct_tectonic():
    # tectonic's own options (--outdir, --makefile-rules, --web-bundle, -Z) reach past the
    # Edit rules; runs compile through jobHunt's scripts/compile_tex.py, which fixes the flags
    for kind in ("apply", "revise"):
        run = {"kind": kind, "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
        allowed = _rules(worker.build_command(run, "claude"), "--allowedTools")
        assert not [r for r in allowed if r.startswith("Bash(tectonic")]
        assert "Bash(python3 scripts/compile_tex.py:*)" in allowed


def _footer_image(cfg):
    from jobarr import profile
    path = profile.footer_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"png")


def test_footer_image_staged_into_out_folder(cfg, conn, monkeypatch):
    _footer_image(cfg)
    run = _claim(conn)
    _go(cfg, conn, run, "done", monkeypatch)
    out = Path(cfg.repo_path) / run["out_folder"]
    assert (out / "footer.png").read_bytes() == b"png"
    assert json.loads((out / "profile.json").read_text())["footer"] is True
    saved = json.loads((Path(cfg.runs.runs_dir) / f"{run['id']}.result.json").read_text())
    assert saved["footer"] is True


def test_footer_off_run_has_no_image_and_records_it(cfg, conn, monkeypatch):
    _footer_image(cfg)
    run = _claim(conn, footer=False)
    out = Path(cfg.repo_path) / run["out_folder"]
    out.mkdir(parents=True)
    (out / "footer.png").write_bytes(b"stale")
    _go(cfg, conn, run, "done", monkeypatch)
    assert not (out / "footer.png").exists()
    assert json.loads((out / "profile.json").read_text())["footer"] is False
    saved = json.loads((Path(cfg.runs.runs_dir) / f"{run['id']}.result.json").read_text())
    assert saved["footer"] is False


def test_footer_wanted_but_no_image_runs_without_it(cfg, conn, monkeypatch):
    run = _claim(conn, footer=True)  # the image was never uploaded
    _go(cfg, conn, run, "done", monkeypatch)
    out = Path(cfg.repo_path) / run["out_folder"]
    assert not (out / "footer.png").exists()
    assert json.loads((out / "profile.json").read_text())["footer"] is False


def _strict_on(cfg):
    """A loaded adapter `strict` whose jobs require the footer (the worker holds its registry
    from start)."""
    from tests.conftest import with_adapter
    with_adapter(cfg, "strict", "requires_footer = True")


def test_footer_required_run_without_the_footer_image_fails_before_claude(cfg, conn, monkeypatch):
    _strict_on(cfg)
    started = []
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: started.append(a))
    for footer in (True, None, False):  # whatever was stored, the adapter requires the footer
        run = dict(_claim(conn, footer=footer, name=f"s{footer}"), job_ats="strict", job_id="1")
        assert worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=5) == "failed"
        assert runs.get_run(conn, run["id"])["error"] == "Upload the footer image on the Profile page first."
    assert started == []


def test_footer_required_run_stored_footer_false_gets_the_footer_at_claim(cfg, conn, monkeypatch):
    _strict_on(cfg)
    _footer_image(cfg)
    monkeypatch.setattr(worker, "notify_user", lambda *a: None)
    run = dict(_claim(conn, footer=False), job_ats="strict", job_id="1")
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    out = Path(cfg.repo_path) / run["out_folder"]
    assert (out / "footer.png").is_file()
    assert json.loads((out / "profile.json").read_text())["footer"] is True


def test_run_from_an_unknown_source_is_an_ordinary_run(cfg, conn, monkeypatch):
    _footer_image(cfg)  # no adapter loaded or set in config for "strict"
    monkeypatch.setattr(worker, "notify_user", lambda *a: None)
    run = dict(_claim(conn, footer=False), job_ats="strict", job_id="1")
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    out = Path(cfg.repo_path) / run["out_folder"]
    assert not (out / "footer.png").exists()
    assert json.loads((out / "profile.json").read_text())["footer"] is False


def test_unmarked_master_with_the_footer_off_fails_before_claude(cfg, conn, monkeypatch):
    live = resume_store.live(conn)
    resume_store.add_version(conn, "\\begin{document}\nhi\n\\end{document}\n", source="dev",
                             note="", expected_live=live["id"])
    started = []
    real_popen = worker.subprocess.Popen
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: started.append(a))
    run = _claim(conn, footer=False)
    assert worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=5) == "failed"
    assert runs.get_run(conn, run["id"])["error"] == "Run the one-time resume update first (see Resume header and footer markers in deploy/DEPLOY.md)."
    assert started == []
    # an unmarked master with the footer on still runs as before
    monkeypatch.setattr(worker.subprocess, "Popen", real_popen)
    _footer_image(cfg)
    run2 = _claim(conn, footer=True, name="two")
    assert _go(cfg, conn, run2, "done", monkeypatch) == "done", runs.get_run(conn, run2["id"])["error"]


def test_old_run_with_null_footer_gets_the_footer(cfg, conn, monkeypatch):
    _footer_image(cfg)
    run = _claim(conn)  # footer NULL, like every run from before the choice
    assert run["footer"] is None
    _go(cfg, conn, run, "done", monkeypatch)
    assert (Path(cfg.repo_path) / run["out_folder"] / "footer.png").is_file()


def test_worker_fails_a_run_without_a_profile(cfg, conn, monkeypatch):
    from jobarr import settings
    settings.set_value(conn, "profile", None)
    started = []
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: started.append(a))
    run = _claim(conn)
    assert worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=5) == "failed"
    assert started == []
    assert runs.get_run(conn, run["id"])["error"] == "Fill in your details on the Profile page first."


def test_protected_paths_cover_the_run_files(cfg):
    with_adapter(cfg, "badge", f"footer_aliases = {(SAMPLE_FOOTER_ALIAS,)!r}")
    argv = worker.agent_argv("claude", "test")
    denied = argv[argv.index("--disallowedTools") + 1].split()
    assert "Edit(./out/**/profile.json)" in denied
    assert "Write(./out/**/letter-template.tex)" in denied
    for name in ("footer.png", SAMPLE_FOOTER_ALIAS):
        assert f"Edit(./out/**/{name})" in denied
        assert f"Write(./out/**/{name})" in denied


def test_save_copy_restages_before_the_check(cfg, conn, monkeypatch):
    seen = {}
    tpl = Path(cfg.repo_path) / "prompts" / "letter-template.tex"
    tpl.parent.mkdir(parents=True, exist_ok=True)
    tpl.write_text("\\begin{document}\nTEMPLATE\n\\end{document}\n")

    def fake_check(repo, out_folder, expect=None):
        folder = Path(repo) / out_folder
        seen["profile"] = json.loads((folder / "profile.json").read_text())
        seen["letter"] = (folder / "letter-template.tex").read_text()
        seen["master"] = (folder / "master.tex").read_text()
        return []

    monkeypatch.setattr(worker.checks, "run_check", fake_check)
    run = _claim(conn)
    out = Path(cfg.repo_path) / run["out_folder"]
    monkeypatch.setenv("FAKE_MODE", "done")
    orig = worker._save_copy

    def tamper(cfg_, run_, out_dir, *a, **k):
        (out_dir / "profile.json").write_text('{"full_name": "Someone Else"}')
        (out_dir / "letter-template.tex").write_text("TAMPERED")
        (out_dir / "master.tex").write_text("TAMPERED")
        return orig(cfg_, run_, out_dir, *a, **k)

    monkeypatch.setattr(worker, "_save_copy", tamper)
    worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=30)
    assert seen["profile"]["full_name"] == "Jordan Avery"
    assert seen["letter"] != "TAMPERED" and "\\begin{document}" in seen["letter"]
    assert seen["master"] == STAGED  # the worker's copy, not the tampered one


def test_done_apply_records_prepared_row(cfg, conn, monkeypatch):
    run = _claim(conn, job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "done" and r["fit"] == 7 and r["error"] is None
    rows = _rows(cfg)
    assert len(rows) == 1
    a = rows[0]
    assert (a["company"], a["role"], a["status"]) == ("Acme", "Eng", "prepared")
    assert a["posting_key"] == "greenhouse/acme/1" and a["run_id"] == run["id"]
    rd = Path(cfg.runs.runs_dir)
    assert (rd / f"{run['id']}.result.json").exists()
    assert (rd / f"{run['id']}.jsonl").read_text().count("\n") == 5


def test_forced_reapply_updates_same_row(cfg, conn, monkeypatch):
    run = _claim(conn, job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    _go(cfg, conn, run, "done", monkeypatch)
    run2 = _claim(conn, name="acme2", job={"ats": "greenhouse", "company": "acme", "job_id": "1"}, force=True)
    assert _go(cfg, conn, run2, "done", monkeypatch) == "done"
    rows = _rows(cfg)
    assert len(rows) == 1 and rows[0]["run_id"] == run2["id"]


def test_tracker_locked_still_done(cfg, conn, monkeypatch):
    import sqlite3

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(worker.applications, "record_prepared", locked)
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "done" and r["error"] == "tracker row not saved: database is locked"


def test_skipped_run_no_tracker_row(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "skipped", monkeypatch) == "skipped"
    assert runs.get_run(conn, run["id"])["fit"] == 2
    assert len(_rows(cfg)) == 0


def test_missing_result_fails_run(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "noresult", monkeypatch) == "failed"
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "failed" and r["error"] == "no result.json written"
    assert len(_rows(cfg)) == 0


def test_invalid_result_fails_run(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "badjson", monkeypatch) == "failed"
    assert "not valid JSON" in runs.get_run(conn, run["id"])["error"]


def test_crash_reports_exit_code_and_stderr(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "crash", monkeypatch) == "failed"
    assert runs.get_run(conn, run["id"])["error"] == "claude exited 3: fatal: something broke"


def test_nonzero_exit_with_valid_result_is_accepted(cfg, conn, monkeypatch):
    run = _claim(conn)
    out = Path(cfg.repo_path) / "out" / "acme"
    out.mkdir(parents=True)
    # fake "crash" exits 3 without touching result.json; a pre-written one is
    # removed as stale, so emulate via a wrapper that writes then exits 1.
    wrapper = Path(cfg.repo_path).parent / "wrap.sh"
    wrapper.write_text(f"#!/bin/sh\nFAKE_MODE=skipped {FAKE} \"$@\"\nexit 1\n")
    wrapper.chmod(0o755)
    st = worker.process_run(cfg, conn, run, claude_bin=str(wrapper), timeout_s=30)
    assert st == "skipped"


def test_timeout_kills_and_fails(cfg, conn, monkeypatch):
    monkeypatch.setattr(worker, "KILL_GRACE_S", 2)
    run = _claim(conn)
    t0 = time.monotonic()
    assert _go(cfg, conn, run, "sleep", monkeypatch, timeout_s=1) == "failed"
    assert time.monotonic() - t0 < 15
    assert runs.get_run(conn, run["id"])["error"].startswith("timed out")


def test_revise_writes_answers_and_skips_tracker(cfg, conn, monkeypatch):
    answers = [{"question": "q", "answer": "yes"}]
    run = _claim(conn, kind="revise", answers=answers)
    assert _go(cfg, conn, run, "skipped", monkeypatch) == "skipped"
    p = Path(cfg.repo_path) / "out" / "acme" / "answers.json"
    assert json.loads(p.read_text()) == answers
    assert len(_rows(cfg)) == 0


def test_revise_writes_change_request(cfg, conn, monkeypatch):
    run = _claim(conn, kind="revise", answers=[], change_request="Fill the page")
    assert _go(cfg, conn, run, "skipped", monkeypatch) == "skipped"
    out = Path(cfg.repo_path) / "out" / "acme"
    assert (out / "change-request.md").read_text() == "Fill the page\n"
    assert json.loads((out / "answers.json").read_text()) == []


def test_revise_without_change_removes_stale_file(cfg, conn, monkeypatch):
    out = Path(cfg.repo_path) / "out" / "acme"
    out.mkdir(parents=True)
    (out / "change-request.md").write_text("old\n")
    run = _claim(conn, kind="revise", answers=[{"question": "q", "answer": "yes"}])
    assert _go(cfg, conn, run, "skipped", monkeypatch) == "skipped"
    assert not (out / "change-request.md").exists()


def test_stale_result_removed_before_run(cfg, conn, monkeypatch):
    out = Path(cfg.repo_path) / "out" / "acme"
    out.mkdir(parents=True)
    (out / "result.json").write_text(json.dumps({
        "status": "done", "fit": 9, "folder": "out/acme", "resume_pdf": "resume.pdf",
        "cover_pdf": "cover.pdf", "questions": [], "tracker_row": {"company": "X", "role": "Y"}}))
    run = _claim(conn)
    assert _go(cfg, conn, run, "noresult", monkeypatch) == "failed"
    assert len(_rows(cfg)) == 0


def test_unexpected_exception_still_finishes_run(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert worker.process_run(cfg, conn, run, claude_bin="/nonexistent/claude", timeout_s=5) == "failed"
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "failed" and r["error"].startswith("worker error:")


def test_run_once_paused_idle_and_processing(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_MODE", "skipped")
    lock = tmp_path / "manual.lock"
    kw = dict(claude_bin=FAKE, manual_lock=str(lock), timeout_s=30)
    assert worker.run_once(cfg, conn, **kw) == "idle"
    assert runs.get_worker_state(conn)["state"] == "idle"
    run = runs.create_run(
        conn, kind="apply", inbox_relpath="jobs/inbox/acme.txt", company="A", title="E")
    import fcntl
    fd = open(lock, "w")
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        assert worker.run_once(cfg, conn, **kw) == "paused"
        assert runs.get_worker_state(conn)["state"] == "paused_manual"
        assert runs.get_run(conn, run)["status"] == "queued"
    finally:
        fd.close()
    assert worker.run_once(cfg, conn, **kw) == "skipped"
    assert runs.get_run(conn, run)["status"] == "skipped"


def test_worker_import_is_stdlib_only():
    code = ("import sys, jobarr.worker; "
            "bad = [m for m in ('flask', 'requests', 'jobarr.feed', 'jobarr.jd', 'jobarr.api') if m in sys.modules]; "
            "sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1])
    assert r.returncode == 0


def test_timeout_kills_whole_process_group(cfg, conn, monkeypatch, tmp_path):
    import os
    pidfile = tmp_path / "pid"
    monkeypatch.setenv("FAKE_PIDFILE", str(pidfile))
    monkeypatch.setattr(worker, "KILL_GRACE_S", 2)
    run = _claim(conn)
    assert _go(cfg, conn, run, "orphan", monkeypatch, timeout_s=1) == "failed"
    pgid = int(pidfile.read_text())
    for _ in range(50):
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    with pytest.raises(ProcessLookupError):
        os.killpg(pgid, 0)


def _old_result(cfg):
    out = Path(cfg.repo_path) / "out" / "acme"
    out.mkdir(parents=True)
    p = out / "result.json"
    p.write_text(json.dumps({
        "status": "skipped", "fit": 4, "folder": "out/acme", "resume_pdf": None,
        "cover_pdf": None, "questions": [], "tracker_row": None}))
    return p


def test_revise_keeps_old_result_and_detects_untouched(cfg, conn, monkeypatch):
    p = _old_result(cfg)
    run = _claim(conn, kind="revise", answers=[])
    assert _go(cfg, conn, run, "noresult", monkeypatch) == "failed"
    assert runs.get_run(conn, run["id"])["error"] == "no result.json written"
    assert p.exists()


def test_revise_done_with_existing_result(cfg, conn, monkeypatch):
    _old_result(cfg)
    run = _claim(conn, kind="revise", answers=[])
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert len(_rows(cfg)) == 0


def test_tracker_other_exception_still_done(cfg, conn, monkeypatch):
    def bad(*a, **k):
        raise ValueError("bad row")
    monkeypatch.setattr(worker.applications, "record_prepared", bad)
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "done" and r["error"] == "tracker row not saved: bad row"


def test_heartbeat_refreshes_worker_state_during_run(cfg, conn, monkeypatch):
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(worker, "HEARTBEAT_S", 0.2)
    monkeypatch.setattr(worker, "KILL_GRACE_S", 2)
    run = _claim(conn)
    runs.set_worker_state(conn, "running", run["id"])
    old = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat(timespec="seconds")
    conn.execute("UPDATE worker_state SET updated_at=?", (old,))
    seen = []
    real = runs.set_worker_state

    def spy(c, state, run_id=None):
        seen.append((state, run_id))
        real(c, state, run_id)
    monkeypatch.setattr(worker.runs, "set_worker_state", spy)
    assert _go(cfg, conn, run, "sleep", monkeypatch, timeout_s=1.5) == "failed"
    assert seen and all(s == ("running", run["id"]) for s in seen)
    ws = runs.get_worker_state(conn, stale_after_s=60)
    assert ws["updated_at"] != old and ws["stale"] is False


def test_nonzero_exit_without_stderr_uses_result_event(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "autherror", monkeypatch) == "failed"
    err = runs.get_run(conn, run["id"])["error"]
    assert err == "claude exited 1: Invalid API key · Please run /login"


def _old_done_result(cfg):
    out = Path(cfg.repo_path) / "out" / "acme"
    out.mkdir(parents=True)
    (out / "result.json").write_text(json.dumps({
        "status": "done", "fit": 7, "folder": "out/acme", "resume_pdf": "R.pdf",
        "cover_pdf": "C.pdf", "questions": ["q"], "tracker_row": None}))
    (out / "R.pdf").write_text("old resume")
    (out / "C.pdf").write_text("old cover")
    return out


def test_failed_revise_restores_previous_pdfs(cfg, conn, monkeypatch):
    out = _old_done_result(cfg)
    run = _claim(conn, kind="revise", answers=[])
    assert _go(cfg, conn, run, "revisefail", monkeypatch) == "failed"
    assert (out / "R.pdf").read_text() == "old resume"
    assert (out / "C.pdf").read_text() == "old cover"
    assert (out / "R.prev.pdf").read_text() == "old resume"


def test_done_revise_keeps_new_pdfs_and_backup(cfg, conn, monkeypatch):
    out = _old_done_result(cfg)
    (out / "resume.pdf").write_text("old")
    run = _claim(conn, kind="revise", answers=[])
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert (out / "resume.pdf").read_text() == ""  # fake recompiled it
    assert (out / "resume.prev.pdf").read_text() == "old"


def _revise_with_clobber(cfg, conn, monkeypatch, mode, timeout_s=30):
    monkeypatch.setattr(worker, "KILL_GRACE_S", 2)
    monkeypatch.setenv("FAKE_CLOBBER", "1")
    out = _old_done_result(cfg)
    run = _claim(conn, kind="revise", answers=[])
    status = _go(cfg, conn, run, mode, monkeypatch, timeout_s=timeout_s)
    return out, run, status


def _assert_restored(out):
    assert (out / "R.pdf").read_text() == "old resume"
    assert (out / "C.pdf").read_text() == "old cover"


def test_revise_timeout_restores_previous_pdfs(cfg, conn, monkeypatch):
    out, run, status = _revise_with_clobber(cfg, conn, monkeypatch, "sleep", timeout_s=1)
    assert status == "failed"
    _assert_restored(out)


def test_revise_without_result_restores_previous_pdfs(cfg, conn, monkeypatch):
    out, run, status = _revise_with_clobber(cfg, conn, monkeypatch, "noresult")
    assert status == "failed"
    _assert_restored(out)


def test_sigterm_mid_revise_kills_run_and_restores_pdfs(cfg, conn, monkeypatch):
    import os
    import signal
    import threading
    monkeypatch.setattr(worker, "_stop", False)
    old = signal.signal(signal.SIGTERM, worker._on_sigterm)
    timer = threading.Timer(1.5, os.kill, (os.getpid(), signal.SIGTERM))
    timer.start()
    t0 = time.monotonic()
    try:
        out, run, status = _revise_with_clobber(cfg, conn, monkeypatch, "sleep")
    finally:
        timer.cancel()
        signal.signal(signal.SIGTERM, old)
    assert time.monotonic() - t0 < 15
    assert status == "failed" and worker._stop is True
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "failed" and r["error"] == "worker stopped during run"
    _assert_restored(out)


def test_sigterm_between_runs_only_requests_stop(monkeypatch):
    import signal
    monkeypatch.setattr(worker, "_stop", False)
    worker._on_sigterm(signal.SIGTERM, None)  # no run active: must not raise
    assert worker._stop is True


def test_second_revise_does_not_back_up_backups(cfg, conn, monkeypatch):
    out = _old_done_result(cfg)
    for _ in range(2):
        run = _claim(conn, kind="revise", answers=[])
        assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert not list(out.glob("*.prev.prev.pdf"))


def test_backup_kept_when_current_result_is_not_done(cfg, conn, monkeypatch):
    out = _old_done_result(cfg)
    res = json.loads((out / "result.json").read_text())
    res.update(status="failed", error="earlier revise failed")
    (out / "result.json").write_text(json.dumps(res))
    (out / "R.prev.pdf").write_text("good resume")
    (out / "R.pdf").write_text("broken")
    run = _claim(conn, kind="revise", answers=[])
    assert _go(cfg, conn, run, "noresult", monkeypatch) == "failed"
    assert (out / "R.prev.pdf").read_text() == "good resume"
    assert (out / "R.pdf").read_text() == "good resume"


def test_feed_run_does_not_notify(cfg, conn, monkeypatch):
    sent = []
    monkeypatch.setattr(worker, "notify_user", sent.append)
    monkeypatch.setattr(worker, "_execute", lambda *a, **k: ("done", 7, None))
    run = dict(_claim(conn), job_ats="greenhouse", job_id="123")
    worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=5)
    assert sent == []


def _demo_job(cfg, job_id="123", ref="R-123"):
    import json as _json
    from tests.conftest import insert_job
    insert_job(cfg, ats="demo", company="acme", company_name="Acme", job_id=job_id, title="Eng",
               raw=_json.dumps({"description": "JD", "demo": {"ref": ref}}))


def test_ping_names_the_adapter_label_and_ref(cfg, demo, conn, monkeypatch):
    from jobarr import plugins
    plugins.load(demo)
    _demo_job(cfg)
    sent = []
    monkeypatch.setattr(worker, "notify_user", sent.append)
    monkeypatch.setattr(worker, "_execute", lambda *a, **k: ("done", 7, None))
    run = dict(_claim(conn), job_ats="demo", job_id="123")
    assert worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=5) == "done"
    monkeypatch.setattr(worker, "_execute", lambda *a, **k: ("skipped", 2, None))
    worker.process_run(cfg, conn, dict(_claim(conn, name="b"), job_ats="demo", job_id="123"),
                       claude_bin=FAKE, timeout_s=5)
    assert sent == ["Jobarr: PDFs ready for Acme, Eng (Demo R-123)",
                    "Jobarr: Acme, Eng (Demo R-123) skipped"]


def test_no_ping_for_a_feed_job(cfg, demo, conn, monkeypatch):
    from jobarr import plugins
    plugins.load(demo)
    sent = []
    monkeypatch.setattr(worker, "notify_user", sent.append)
    monkeypatch.setattr(worker, "_execute", lambda *a, **k: ("done", 7, None))
    for i, ats in enumerate(("greenhouse", "nope", None)):  # nope: no adapter loaded
        run = dict(_claim(conn, name=f"f{i}"), job_ats=ats, job_id="123")
        worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=5)
    assert sent == []


def test_source_notes_are_protected():
    assert "Edit(./out/**/source-notes.md)" in worker.disallowed_tools()
    assert "Write(./out/**/source-notes.md)" in worker.disallowed_tools()


def _apply_run(title, ats):
    return {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a",
            "company": "Acme", "title": title, "job_ats": ats, "job_id": "1"}


def test_file_name_uses_the_adapters_clean_title(cfg):
    from tests.conftest import with_adapter
    with_adapter(cfg, "tidy", """
        def clean_title(self, title):
            return title.replace(" (REF-0001)", "")
    """)
    argv = worker.build_command(_apply_run("Data Analyst (REF-0001)", "tidy"), "claude")
    assert argv[2] == "/apply-auto jobs/inbox/a.txt out/a name=AcmeDA"


def test_feed_job_title_is_not_cleaned(cfg, demo):
    from jobarr import plugins
    plugins.load(demo)
    # a job site's reference tag is only stripped by that site's adapter
    argv = worker.build_command(_apply_run("Data Analyst (REF-0001)", "greenhouse"), "claude")
    assert argv[2] == "/apply-auto jobs/inbox/a.txt out/a name=AcmeDAR0"
    argv = worker.build_command(_apply_run("Data Analyst (REF-0001)", "demo"), "claude")
    assert argv[2] == "/apply-auto jobs/inbox/a.txt out/a name=AcmeDAR0"  # demo has no clean_title


def test_worker_stages_the_adapters_prompt_notes(cfg, conn, monkeypatch):
    from tests.conftest import insert_job, with_adapter
    acfg = with_adapter(cfg, "noted", """
        def prompt_notes(self, job):
            return "Address the letter to " + job["company_name"] + "."
    """)
    insert_job(cfg, ats="noted", company="acme", company_name="Acme", job_id="7")
    run = _claim(conn, name="n", job={"ats": "noted", "company": "acme", "job_id": "7"})
    _go(acfg, conn, run, "done", monkeypatch)
    notes = Path(cfg.repo_path) / run["out_folder"] / "source-notes.md"
    assert notes.read_text(encoding="utf-8") == "Address the letter to Acme.\n"
    # a revise of the same job keeps them
    rev = _claim(conn, kind="revise", name="n", answers=[], parent_id=run["id"],
                 job={"ats": "noted", "company": "acme", "job_id": "7"})
    _go(acfg, conn, rev, "done", monkeypatch)
    assert notes.is_file()


def test_adapter_review_warnings_hold_the_run(cfg, conn, monkeypatch):
    from tests.conftest import insert_job, with_adapter
    acfg = with_adapter(cfg, "noted", '''
        def review_warnings(self, job):
            return ["Read the posting's instructions for " + job["company_name"] + ".", 3, "  "]
    ''')
    insert_job(cfg, ats="noted", company="acme", company_name="Acme", job_id="7")
    run = _claim(conn, name="n", job={"ats": "noted", "company": "acme", "job_id": "7"})
    assert _go(acfg, conn, run, "done", monkeypatch) == "done"
    w = _saved(cfg, run)["warnings"]
    assert w[0] == "Read the posting's instructions for Acme."
    assert 3 not in w and "" not in w
    # a revise of the same job is held again
    rev = _claim(conn, kind="revise", name="n", answers=[], parent_id=run["id"],
                 job={"ats": "noted", "company": "acme", "job_id": "7"})
    _go(acfg, conn, rev, "done", monkeypatch)
    assert _saved(cfg, rev)["warnings"][0] == "Read the posting's instructions for Acme."


def test_review_warnings_that_raise_become_a_warning(cfg, conn, monkeypatch):
    from tests.conftest import with_adapter
    acfg = with_adapter(cfg, "noted", '''
        def review_warnings(self, job):
            raise RuntimeError("bad posting")
    ''')
    run = _claim(conn, name="n", job={"ats": "noted", "company": "acme", "job_id": "404"})
    _go(acfg, conn, run, "done", monkeypatch)
    assert _saved(cfg, run)["warnings"][0] == "Instructions check failed: bad posting"


def test_skipped_run_gets_no_review_warnings(cfg, conn, monkeypatch):
    # A guard: it passes before the change too. No failure mode writes a saved copy,
    # so a skipped run is the one that proves a run that is not done gets no warnings.
    from tests.conftest import with_adapter
    acfg = with_adapter(cfg, "noted", '''
        def review_warnings(self, job):
            return ["should not appear"]
    ''')
    run = _claim(conn, name="n", job={"ats": "noted", "company": "acme", "job_id": "7"})
    _go(acfg, conn, run, "skipped", monkeypatch)
    assert "warnings" not in _saved(cfg, run)


def test_review_warning_alone_holds_a_clean_run(cfg, conn, monkeypatch):
    from tests.conftest import with_adapter
    acfg = with_adapter(cfg, "noted", '''
        def review_warnings(self, job):
            return ["Read the instructions."]
    ''')
    scripts = Path(cfg.repo_path) / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    files = [{"file": f"{n}.pdf", "kind": k, "pages": 1, "footer": f, "footer_expected": e if k == "resume" else None,
              "wrapped_skills": [], "layout": [], "lint": []}
             for n, k, f, e in (("resume", "resume", False, False), ("cover", "cover", None, None))]
    data = {"ok": True, "files": files}
    (scripts / "check.py").write_text(f"import json\nprint(json.dumps({data!r}))\n")
    run = _claim(conn, name="n", footer=False, job={"ats": "noted", "company": "acme", "job_id": "7"})
    _go(acfg, conn, run, "done", monkeypatch)
    assert _saved(cfg, run)["warnings"] == ["Read the instructions."]


def test_prompt_notes_still_written_when_the_stored_job_is_gone(cfg, conn, monkeypatch):
    from tests.conftest import with_adapter
    acfg = with_adapter(cfg, "noted", """
        def prompt_notes(self, job):
            return "Rules for " + job["company_name"] + " / " + job["ats"] + "."
    """)
    run = _claim(conn, name="n", job={"ats": "noted", "company": "acme", "job_id": "404"})
    _go(acfg, conn, run, "done", monkeypatch)  # no jobs row: get_job returns None
    notes = Path(cfg.repo_path) / run["out_folder"] / "source-notes.md"
    assert notes.read_text(encoding="utf-8") == "Rules for Acme / noted.\n"


# ------------------------------------------------------------------ memory
from jobarr import memory  # noqa: E402

UPD = '[{"op":"add","topic":"cloud","fact":"No AWS."}]'


def _out(cfg):
    return Path(cfg.repo_path) / "out" / "acme"


def test_memory_md_written_for_apply(cfg, conn, monkeypatch):
    memory.add_fact(conn, "eligibility", "Authorised to work here.", "seed")
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert "Authorised to work here." in (_out(cfg) / "memory.md").read_text()
    assert (_out(cfg) / "saw_memory").read_text() == "True"


def test_memory_md_written_when_empty(cfg, conn, monkeypatch):
    run = _claim(conn)
    _go(cfg, conn, run, "skipped", monkeypatch)
    assert "No facts yet." in (_out(cfg) / "memory.md").read_text()


def test_memory_md_overwrites_stale_copy(cfg, conn, monkeypatch):
    _out(cfg).mkdir(parents=True)
    (_out(cfg) / "memory.md").write_text("STALE")
    run = _claim(conn)
    _go(cfg, conn, run, "skipped", monkeypatch)
    assert "STALE" not in (_out(cfg) / "memory.md").read_text()


def test_revise_applies_memory_updates(cfg, conn, monkeypatch):
    monkeypatch.setenv("FAKE_MEMORY_UPDATES", UPD)
    run = _claim(conn, kind="revise", answers=[{"question": "AWS?", "answer": "no"}])
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    facts = memory.list_facts(conn)
    assert [(f["fact"], f["source"]) for f in facts] == [("No AWS.", f"answer:{run['id']}")]
    assert (_out(cfg) / "saw_memory").read_text() == "True"


def test_revise_bad_memory_updates_still_done(cfg, conn, monkeypatch):
    monkeypatch.setenv("FAKE_MEMORY_UPDATES", '[{"op":"update","id":999,"fact":"x."}]')
    run = _claim(conn, kind="revise", answers=[{"question": "q", "answer": "a"}])
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "done" and r["error"] is None
    assert memory.list_facts(conn) == []


def test_apply_never_applies_memory_updates(cfg, conn, monkeypatch):
    monkeypatch.setenv("FAKE_MEMORY_UPDATES", UPD)
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert memory.list_facts(conn) == []


# ---- Phase 3: name, report.md, check warnings ----

def test_build_command_passes_name():
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0,
           "company": "Acme Corp", "title": "Software Engineer"}
    assert worker.build_command(run, "claude")[2] == "/apply-auto jobs/inbox/a.txt out/a name=AcmeSE"
    run["force"] = 1
    assert worker.build_command(run, "claude")[2] == "/apply-auto jobs/inbox/a.txt out/a name=AcmeSE force"


def test_build_command_no_name_when_blank():
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0,
           "company": "", "title": ""}
    assert worker.build_command(run, "claude")[2] == "/apply-auto jobs/inbox/a.txt out/a"


def test_allowed_tools_include_check_script():
    run = {"kind": "apply", "inbox_relpath": "jobs/inbox/a.txt", "out_folder": "out/a", "force": 0}
    argv = worker.build_command(run, "claude")
    assert "Bash(python3 scripts/check.py:*)" in argv[argv.index("--allowedTools") + 1]


def _saved(cfg, run):
    return json.loads((Path(cfg.runs.runs_dir) / f"{run['id']}.result.json").read_text())


def test_report_md_folded_into_saved_copy(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "done_report", monkeypatch) == "done"
    out = Path(cfg.repo_path) / run["out_folder"]
    assert "report_md" not in json.loads((out / "result.json").read_text())
    assert _saved(cfg, run)["report_md"] == (out / "report.md").read_text()


def test_old_result_with_report_md_still_works(cfg, conn, monkeypatch):
    monkeypatch.setenv("FAKE_REPORT_IN_RESULT", "1")
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert _saved(cfg, run)["report_md"] == "## old style report"


def test_revise_failure_restores_report(cfg, conn, monkeypatch):
    out = _old_done_result(cfg)
    (out / "report.md").write_text("old")
    run = _claim(conn, kind="revise", answers=[])
    assert _go(cfg, conn, run, "revisefail", monkeypatch) == "failed"
    assert (out / "report.md").read_text() == "old"
    # jobhub's copy shows the report that is actually on disk, not the rolled-back one
    assert _saved(cfg, run)["report_md"] == "old"


def test_revise_failure_removes_a_report_it_created(cfg, conn, monkeypatch):
    # a folder from before report.md existed: the failed revise's new report must not stay
    out = _old_done_result(cfg)
    monkeypatch.setenv("FAKE_WRITE_REPORT", "1")
    run = _claim(conn, kind="revise", answers=[])
    assert _go(cfg, conn, run, "revisefail", monkeypatch) == "failed"
    assert not (out / "report.md").exists()
    assert "report_md" not in _saved(cfg, run)


def test_warnings_saved_from_check(cfg, conn, monkeypatch):
    scripts = Path(cfg.repo_path) / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    data = {"ok": False, "files": [{"file": "resume.pdf", "kind": "resume", "pages": 2, "footer": True,
                                    "wrapped_skills": [], "layout": [], "lint": []}]}
    (scripts / "check.py").write_text(f"import json\nprint(json.dumps({data!r}))\n")
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert _saved(cfg, run)["warnings"] == [
        "resume.pdf: 2 pages",
        "cover.pdf: not checked (the check found no PDF with that name)",
    ]
    assert runs.get_run(conn, run["id"])["status"] == "done"


def test_footer_off_run_with_an_ok_check_has_no_warnings(cfg, conn, monkeypatch):
    scripts = Path(cfg.repo_path) / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    files = [{"file": f"{n}.pdf", "kind": k, "pages": 1, "footer": f, "footer_expected": e if k == "resume" else None,
              "wrapped_skills": [], "layout": [], "lint": []}
             for n, k, f, e in (("resume", "resume", False, False), ("cover", "cover", None, None))]
    data = {"ok": True, "files": files}
    (scripts / "check.py").write_text(f"import json\nprint(json.dumps({data!r}))\n")
    run = _claim(conn, footer=False)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert _saved(cfg, run)["warnings"] == []


def test_no_check_script_holds_the_run_with_a_warning(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert _saved(cfg, run)["warnings"] == ["Check could not run: scripts/check.py not found"]
    assert runs.get_run(conn, run["id"])["status"] == "done"


# ---- the pool: several runs at once (batch flow, Part 1) ----

def _queue(conn, name, kind="apply", **kw):
    return runs.create_run(conn, kind=kind, inbox_relpath=f"jobs/inbox/{name}.txt",
                           company="Acme", title="Eng", **kw)


def _pool(cfg, tmp_path, timeout_s=30):
    return worker.Pool(cfg, claude_bin=FAKE, manual_lock=str(tmp_path / "manual.lock"),
                       timeout_s=timeout_s)


def _wait_for(pred, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _status(cfg, rid):
    c = runs.connect(cfg.runs.runs_db)
    try:
        return runs.get_run(c, rid)["status"]
    finally:
        c.close()


def test_pool_runs_two_at_once(cfg, conn, monkeypatch, tmp_path):
    from jobarr import settings
    monkeypatch.setenv("FAKE_MODE", "skipped")
    monkeypatch.setenv("FAKE_DELAY", "1")
    settings.set_concurrency(conn, 2)
    a, b = _queue(conn, "a"), _queue(conn, "b")
    pool = _pool(cfg, tmp_path)
    assert pool.fill(conn) == "busy"
    assert sorted(pool.active()) == [a, b]
    assert _status(cfg, a) == "running" and _status(cfg, b) == "running"
    pool.join(15)
    assert _status(cfg, a) == "skipped" and _status(cfg, b) == "skipped"
    assert pool.active() == []
    assert pool.fill(conn) == "idle"


def test_pool_respects_setting_change(cfg, conn, monkeypatch, tmp_path):
    from jobarr import settings
    monkeypatch.setenv("FAKE_MODE", "skipped")
    monkeypatch.setenv("FAKE_DELAY", "1.5")
    settings.set_concurrency(conn, 1)
    a, b = _queue(conn, "a"), _queue(conn, "b")
    pool = _pool(cfg, tmp_path)
    pool.fill(conn)
    assert pool.active() == [a] and _status(cfg, b) == "queued"
    settings.set_concurrency(conn, 2)
    pool.fill(conn)
    assert sorted(pool.active()) == [a, b]
    pool.join(15)


def test_pool_manual_lock_stops_new_claims_only(cfg, conn, monkeypatch, tmp_path):
    import fcntl
    from jobarr import settings
    monkeypatch.setenv("FAKE_MODE", "skipped")
    monkeypatch.setenv("FAKE_DELAY", "1")
    settings.set_concurrency(conn, 1)
    a, b = _queue(conn, "a"), _queue(conn, "b")
    pool = _pool(cfg, tmp_path)
    pool.fill(conn)
    settings.set_concurrency(conn, 2)
    fd = open(tmp_path / "manual.lock", "w")
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        assert pool.fill(conn) == "paused"
        assert pool.active() == [a] and _status(cfg, b) == "queued"
        pool.join(15)
        assert _status(cfg, a) == "skipped" and _status(cfg, b) == "queued"
    finally:
        fd.close()


def test_pool_same_folder_waits(cfg, conn, monkeypatch, tmp_path):
    from jobarr import settings
    monkeypatch.setenv("FAKE_MODE", "skipped")
    monkeypatch.setenv("FAKE_DELAY", "1")
    settings.set_concurrency(conn, 2)
    a = _queue(conn, "acme")
    pool = _pool(cfg, tmp_path)
    pool.fill(conn)
    # a revise for the same folder (create_run refuses it while one is active)
    conn.execute(
        "INSERT INTO runs (kind, inbox_relpath, out_folder, answers_json, status, created_at)"
        " VALUES ('revise', 'jobs/inbox/acme.txt', 'out/acme', '[]', 'queued', '2026-11-12T00:00:00+00:00')")
    b = int(conn.execute("SELECT MAX(id) FROM runs").fetchone()[0])
    pool.fill(conn)
    assert pool.active() == [a] and _status(cfg, b) == "queued"
    pool.join(15)


def test_sigterm_finishes_all_running(cfg, conn, monkeypatch, tmp_path):
    from jobarr import settings
    monkeypatch.setattr(worker, "_stop", False)
    monkeypatch.setattr(worker, "KILL_GRACE_S", 2)
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_CLOBBER", "1")
    settings.set_concurrency(conn, 2)
    out = _old_done_result(cfg)  # out/acme, with PDFs
    rev = _queue(conn, "acme", kind="revise", answers=[])
    app = _queue(conn, "beta")
    pool = _pool(cfg, tmp_path)
    pool.fill(conn)
    assert sorted(pool.active()) == [rev, app]
    assert _wait_for(lambda: (out / "R.pdf").read_text() == "half-written", 10)
    t0 = time.monotonic()
    pool.stop_all()
    pool.join(25)
    assert time.monotonic() - t0 < 10
    c = runs.connect(cfg.runs.runs_db)
    try:
        for rid in (rev, app):
            r = runs.get_run(c, rid)
            assert r["status"] == "failed" and r["error"] == "worker stopped during run"
    finally:
        c.close()
    _assert_restored(out)


def test_sigterm_handler_only_sets_stop(monkeypatch):
    import signal
    monkeypatch.setattr(worker, "_stop", False)
    monkeypatch.setattr(worker, "_in_wait", True, raising=False)
    worker._on_sigterm(signal.SIGTERM, None)  # never raises, even mid-run
    assert worker._stop is True


# ---- the Claude usage limit (batch flow, Part 1) ----

def test_limit_requeues_and_pauses_claims(cfg, conn, monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    monkeypatch.setenv("FAKE_MODE", "limit")
    at = int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())
    monkeypatch.setenv("FAKE_LIMIT_TEXT", f"Claude AI usage limit reached|{at}")
    a = _queue(conn, "a")
    pool = _pool(cfg, tmp_path)
    pool.fill(conn)
    pool.join(15)
    r = runs.get_run(conn, a)
    assert r["status"] == "queued" and r["limit_strikes"] == 1 and r["started_at"] is None
    assert pool.limit_until is not None
    assert abs(pool.limit_until.timestamp() - at) < 2
    assert pool.fill(conn) == "limit"
    assert runs.get_run(conn, a)["status"] == "queued"
    worker._write_state(conn, "limit", pool)
    st = runs.get_worker_state(conn)
    assert st["state"] == "limit_wait" and st["limit_until"]


def test_limit_wait_ends_at_reset(cfg, conn, monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    monkeypatch.setenv("FAKE_MODE", "skipped")
    pool = _pool(cfg, tmp_path)
    pool.limit_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    _queue(conn, "a")
    assert pool.fill(conn) == "busy"
    assert pool.limit_until is None
    pool.join(15)


def test_limit_third_strike_fails(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_MODE", "limit")
    a = _queue(conn, "a")
    pool = _pool(cfg, tmp_path)
    for _ in range(3):
        pool.limit_until = None
        pool.fill(conn)
        pool.join(15)
    r = runs.get_run(conn, a)
    assert r["status"] == "failed" and r["error"] == "Claude usage limit reached; tried 3 times"


def test_limit_revise_restores_pdfs(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_MODE", "limit")
    monkeypatch.setenv("FAKE_CLOBBER", "1")
    out = _old_done_result(cfg)
    rev = _queue(conn, "acme", kind="revise", answers=[])
    pool = _pool(cfg, tmp_path)
    pool.fill(conn)
    pool.join(15)
    assert runs.get_run(conn, rev)["status"] == "queued"
    _assert_restored(out)


# ---- master resume snapshot (Resume page)

def test_run_without_master_fails_loudly(cfg, conn, monkeypatch):
    settings.set_value(conn, resume_store.LIVE_KEY, None)
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "failed"
    row = runs.get_run(conn, run["id"])
    assert row["status"] == "failed" and row["error"] == "No master resume in Jobarr"
    assert not (_out(cfg) / "saw_memory").exists()


def test_master_snapshot_written_and_recorded(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert (_out(cfg) / "master.tex").read_text(encoding="utf-8") == STAGED
    assert runs.get_run(conn, run["id"])["master_version_id"] == resume_store.live_id(conn)


def test_master_rewritten_before_check(cfg, conn, monkeypatch):
    seen = {}

    def fake_check(repo_path, out_folder, timeout_s=60, expect=()):
        seen["master"] = (Path(repo_path) / out_folder / "master.tex").read_text(encoding="utf-8")
        return []

    monkeypatch.setattr(checks, "run_check", fake_check)
    monkeypatch.setenv("FAKE_TAMPER_MASTER", "1")
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    assert seen["master"] == STAGED


def test_disallowed_includes_master_snapshot():
    assert "Edit(./out/**/master.tex)" in worker.disallowed_tools()
    assert "Write(./out/**/master.tex)" in worker.disallowed_tools()


# ------------------------------------------------- the CLI version in the start-up log
def _script(tmp_path, body):
    p = tmp_path / "fake-claude-version"
    p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    p.chmod(0o755)
    return str(p)


def test_claude_version_reads_the_first_line(tmp_path):
    fake = _script(tmp_path, 'echo "9.8.7 (Claude Code)"')
    assert worker._claude_version(fake) == "claude 9.8.7 (Claude Code)"


def test_claude_version_never_raises(tmp_path):
    assert worker._claude_version(str(tmp_path / "missing")).startswith("claude version unknown")
    assert worker._claude_version(_script(tmp_path, "exit 3")) == "claude version unknown (exit 3)"


# ---- the final write: retried, and a run it never reaches is failed by the pool ----

def test_final_write_is_retried(cfg, conn, monkeypatch):
    import sqlite3
    monkeypatch.setattr(worker, "FINISH_RETRY_S", 0)
    real, calls = runs.finish_run, []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **kw)

    monkeypatch.setattr(runs, "finish_run", flaky)
    run = _claim(conn)
    assert _go(cfg, conn, run, "skipped", monkeypatch) == "skipped"
    assert len(calls) == 3
    assert runs.get_run(conn, run["id"])["status"] == "skipped"


def test_final_write_gives_up_after_three_tries(cfg, conn, monkeypatch):
    import sqlite3
    monkeypatch.setattr(worker, "FINISH_RETRY_S", 0)
    calls = []

    def broken(*a, **kw):
        calls.append(1)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(runs, "finish_run", broken)
    run = _claim(conn)
    with pytest.raises(sqlite3.OperationalError):
        _go(cfg, conn, run, "skipped", monkeypatch)
    assert len(calls) == 3


def test_pool_fails_a_run_whose_final_write_never_lands(cfg, conn, monkeypatch, tmp_path):
    import sqlite3
    monkeypatch.setattr(worker, "FINISH_RETRY_S", 0)
    monkeypatch.setenv("FAKE_MODE", "skipped")

    def broken(*a, **kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(runs, "finish_run", broken)
    a = _queue(conn, "a")
    pool = _pool(cfg, tmp_path)
    pool.fill(conn)
    pool.join(15)
    assert _status(cfg, a) == "running"  # its thread is gone; nothing owns the row
    assert pool.fill(conn) == "idle"
    r = runs.get_run(conn, a)
    assert r["status"] == "failed" and r["error"] == worker.LOST_ERROR and r["finished_at"]
    # the folder is free again: a new run for the same inbox file can be queued
    assert _queue(conn, "a") != a


def test_pool_leaves_a_live_run_alone(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_MODE", "skipped")
    monkeypatch.setenv("FAKE_DELAY", "1")
    a = _queue(conn, "a")
    pool = _pool(cfg, tmp_path)
    assert pool.fill(conn) == "busy"
    assert pool.fill(conn) == "busy"  # the sweep runs with the run still going
    assert _status(cfg, a) == "running"
    pool.join(15)
    assert _status(cfg, a) == "skipped"


# ---- first-run setup: the worker reports whether Claude is signed in ----

def test_worker_marks_login_missing_on_a_sign_in_error(cfg, conn, monkeypatch):
    run = _claim(conn)
    assert settings.get_value(conn, "worker.claude_login") is None
    assert _go(cfg, conn, run, "autherror", monkeypatch) == "failed"
    assert settings.get_value(conn, "worker.claude_login") == "missing"


def test_signed_out_text_is_matched_case_insensitively():
    assert worker._signed_out("claude exited 1: INVALID API KEY")
    assert worker._signed_out("claude exited 1: please run /login")
    assert not worker._signed_out("claude exited 1: boom") and not worker._signed_out(None)


def test_signed_out_ignores_text_claude_wrote_into_result_json():
    assert not worker._signed_out("The posting says: Invalid API key, please run /login")


def test_a_failed_result_quoting_the_sign_in_text_does_not_mark_missing(cfg, conn, monkeypatch):
    monkeypatch.setattr(worker, "_execute", lambda *a, **k: ("failed", None, "JD says: Invalid API key"))
    run = _claim(conn)
    assert worker.process_run(cfg, conn, run, claude_bin=FAKE, timeout_s=30) == "failed"
    assert settings.get_value(conn, "worker.claude_login") is None


def _creds(home, text="{}"):
    f = home / ".claude" / ".credentials.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    return f


def test_missing_mark_holds_until_the_login_file_changes(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    f = _creds(tmp_path)
    run = _claim(conn)
    assert _go(cfg, conn, run, "autherror", monkeypatch) == "failed"
    assert settings.get_value(conn, "worker.claude_login") == "missing"
    worker._report_login_now(conn)  # file there, but the same one the failed run used
    assert settings.get_value(conn, "worker.claude_login") == "missing"
    import os
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # signed in again
    worker._report_login_now(conn)
    assert settings.get_value(conn, "worker.claude_login") == "ok"


def test_missing_mark_clears_at_worker_start(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    _creds(tmp_path)
    run = _claim(conn)
    _go(cfg, conn, run, "autherror", monkeypatch)
    worker._report_login_now(conn, first=True)
    assert settings.get_value(conn, "worker.claude_login") == "ok"


def test_a_run_that_gets_through_claude_clears_the_missing_mark(cfg, conn, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    _creds(tmp_path)
    run = _claim(conn)
    _go(cfg, conn, run, "autherror", monkeypatch)
    assert settings.get_value(conn, "worker.claude_login") == "missing"
    run2 = _claim(conn, name="beta")
    assert _go(cfg, conn, run2, "skipped", monkeypatch) == "skipped"
    assert settings.get_value(conn, "worker.claude_login") == "ok"


def test_login_report_survives_an_unreadable_home(conn, monkeypatch):
    def boom():
        raise RuntimeError("no home")
    monkeypatch.setattr(worker.Path, "home", staticmethod(boom))
    worker._report_login_now(conn)  # must not raise
    worker._report_login(conn, "missing", stamp=True)
    assert settings.get_value(conn, "worker.claude_login") == "missing"


def test_a_run_queued_before_undo_to_the_template_is_refused(cfg, conn, monkeypatch):
    c = runs.connect(cfg.runs.runs_db)
    try:
        resume_store.add_version(c, MASTER, source="template", note="", expected_live=resume_store.live_id(c))
    finally:
        c.close()
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "failed"
    r = runs.get_run(conn, run["id"])
    assert r["error"] == setup_state.RESUME_FIRST


def test_prepared_uses_job_url_when_tracker_row_has_id(cfg, conn):
    from pathlib import Path
    (Path(cfg.inbox_dir) / "acme.txt").write_text(
        "# jobhub intake\n# company: Acme\n# title: Eng\n# url: https://jobs.example/5\n\nJD\n",
        encoding="utf-8")
    run = _claim(conn)
    worker._record_prepared(cfg, run, {"posting_id_or_url": "12345", "company": "Acme", "role": "Eng"})
    assert _rows(cfg)[0]["posting_url"] == "https://jobs.example/5"


def test_record_prepared_adapter_run_gets_no_link_from_header(cfg, demo, conn):
    from pathlib import Path
    from jobarr import plugins
    plugins.load(demo)  # a job whose source is a loaded adapter gets no link
    (Path(cfg.inbox_dir) / "sc.txt").write_text(
        "# jobhub intake\n# company: Acme\n# title: Eng\n# url: https://demo.example/job/100\n\nJD\n",
        encoding="utf-8")
    run = dict(_claim(conn, name="sc"), job_ats="demo", job_company="acme", job_id="100")
    worker._record_prepared(cfg, run, {"posting_id_or_url": "100", "company": "Acme", "role": "Eng"})
    assert _rows(cfg)[0]["posting_url"] is None


def test_record_prepared_works_without_jobwatch(cfg, conn, monkeypatch):
    import sys
    from pathlib import Path
    import jobarr
    for name in ("jobarr.db", "jobarr.intake", "jobarr.jd"):
        monkeypatch.delitem(sys.modules, name, raising=False)
        monkeypatch.delattr(jobarr, name.split(".")[1], raising=False)
    monkeypatch.setitem(sys.modules, "jobarr.feed", None)
    monkeypatch.setitem(sys.modules, "jobarr.feed.db", None)
    monkeypatch.setitem(sys.modules, "requests", None)
    (Path(cfg.inbox_dir) / "acme.txt").write_text(
        "# jobhub intake\n# company: Acme\n# title: Eng\n# url: https://jobs.example/6\n\nJD\n",
        encoding="utf-8")
    run = _claim(conn)
    worker._record_prepared(cfg, run, {"posting_id_or_url": "99", "company": "Acme", "role": "Eng"})
    assert _rows(cfg)[0]["posting_url"] == "https://jobs.example/6"
    runs.finish_run(conn, run["id"], "done", fit=7)
    feed = _claim(conn, name="f", job={"ats": "greenhouse", "company": "acme", "job_id": "1"})
    worker._record_prepared(cfg, feed, {"company": "Other", "role": "Dev"})
    assert len(_rows(cfg)) == 2


def test_worker_loads_adapters_without_flask():
    """The worker image has neither Flask nor jobwatch: the demo adapter must still load next
    to `import jobarr.worker` (each adapter's own suite checks it the same way)."""
    root = Path(__file__).parents[1]
    code = f'''
import sys
sys.modules["jobarr.feed"] = None
sys.modules["requests"] = None
sys.modules["flask"] = None
import jobarr.worker
from jobarr import plugins
class C:
    adapters_dir = {str(root / "examples" / "adapter-demo")!r}
    adapters = {{}}
    raw = {{}}
reg = plugins.load(C())
assert reg.keys() == [*plugins.BUILTIN, "demo"] and not reg.errors, (reg.keys(), reg.errors)
assert "flask" not in [m for m, v in sys.modules.items() if v is not None]
'''
    r = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ---- memory routing: each run gets only the facts it needs ----

def _jd(cfg, text, name="acme"):
    (Path(cfg.repo_path) / "jobs" / "inbox" / f"{name}.txt").write_text(text, encoding="utf-8")


def test_memory_md_is_a_relevant_subset(cfg, conn, monkeypatch):
    memory.add_fact(conn, "eligibility", "Authorised to work here.", "seed")
    memory.add_fact(conn, "languages", "Writes Python daily.", "seed")
    memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    _jd(cfg, "We need someone strong in Python and Django.")
    run = _claim(conn)
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    md = (_out(cfg) / "memory.md").read_text()
    assert "Authorised to work here." in md and "Writes Python daily." in md
    assert "No AWS experience." not in md
    assert "1 omitted" in md


def test_memory_md_answers_only_with_form_questions(cfg, conn, monkeypatch):
    memory.add_fact(conn, "answers", "Q: What is your notice period? A: Two weeks.", "answer:1")
    _jd(cfg, "Barista wanted.")
    run = _claim(conn)
    _go(cfg, conn, run, "done", monkeypatch)
    assert "notice period" not in (_out(cfg) / "memory.md").read_text()
    out = _out(cfg)
    out.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(worker, "_stage_form_questions", lambda c, r, o: [
        {"question": "What notice period do you have?", "answer": "", "needs_user": False, "edited": False}])
    run = _claim(conn, name="acme2")
    run2 = dict(run, out_folder=run["out_folder"])
    _go(cfg, conn, run2, "done", monkeypatch)
    assert "notice period" in (Path(cfg.repo_path) / run["out_folder"] / "memory.md").read_text()


def test_revise_memory_updates_see_all_facts_not_only_the_subset(cfg, conn, monkeypatch):
    fid = memory.add_fact(conn, "cloud", "No AWS experience.", "seed")
    memory.add_fact(conn, "data", "Knows SQL.", "seed")
    _jd(cfg, "Barista wanted.")
    monkeypatch.setenv("FAKE_MEMORY_UPDATES", json.dumps(
        [{"op": "update", "id": fid, "fact": "Used AWS S3 once."},
         {"op": "add", "topic": "data", "fact": "knows sql."}]))  # a duplicate of an omitted fact
    run = _claim(conn, kind="revise", answers=[{"question": "AWS?", "answer": "S3 once"}])
    assert _go(cfg, conn, run, "done", monkeypatch) == "done"
    md = (_out(cfg) / "memory.md").read_text()
    assert "No AWS experience." not in md and "Knows SQL." not in md  # both were omitted
    assert sorted(f["fact"] for f in memory.list_facts(conn)) == ["Knows SQL.", "Used AWS S3 once."]


def test_revise_keeps_facts_the_change_request_mentions(cfg, conn, monkeypatch):
    memory.add_fact(conn, "other", "Volunteers teaching kids chess on weekends.", "seed")
    memory.add_fact(conn, "other", "Collects stamps.", "seed")
    _jd(cfg, "Barista wanted.")
    run = _claim(conn, kind="revise", change_request="Add my chess volunteers experience")
    _go(cfg, conn, run, "done", monkeypatch)
    md = (_out(cfg) / "memory.md").read_text()
    assert "chess" in md and "stamps" not in md


def _cancel_soon(cfg, run_id, delay=1.5):
    import threading
    def ask():
        c = runs.connect(cfg.runs.runs_db)
        try:
            assert runs.cancel_run(c, run_id) == "stopping"
        finally:
            c.close()
    t = threading.Timer(delay, ask)
    t.start()
    return t


def test_cancel_request_kills_running_revise_and_restores_pdfs(cfg, conn, monkeypatch):
    from jobarr import api_runs
    monkeypatch.setattr(worker, "KILL_GRACE_S", 2)
    monkeypatch.setenv("FAKE_CLOBBER", "1")
    out = _old_done_result(cfg)
    run = _claim(conn, kind="revise", answers=[])
    timer = _cancel_soon(cfg, run["id"])
    t0 = time.monotonic()
    try:
        status = _go(cfg, conn, run, "sleep", monkeypatch)
    finally:
        timer.cancel()
    assert time.monotonic() - t0 < 15
    assert status == "canceled"
    _assert_restored(out)
    r = runs.get_run(conn, run["id"])
    assert r["status"] == "canceled" and r["error"] == "Canceled while running"
    assert r["finished_at"] and r["status"] in api_runs.RERUNNABLE
    # the folder is free again: a rerun can be queued and claimed
    runs.create_run(conn, kind="revise", inbox_relpath=r["inbox_relpath"], company="Acme",
                    title="Eng", answers=[], parent_id=r["id"])
    assert runs.claim_next(conn) is not None


def test_cancel_request_on_apply_leaves_no_result(cfg, conn, monkeypatch):
    monkeypatch.setattr(worker, "KILL_GRACE_S", 2)
    run = _claim(conn)
    timer = _cancel_soon(cfg, run["id"])
    try:
        assert _go(cfg, conn, run, "sleep", monkeypatch) == "canceled"
    finally:
        timer.cancel()
    assert not (Path(cfg.repo_path) / run["out_folder"] / "result.json").exists()
    assert _rows(cfg) == []


def test_cancel_run_states(conn):
    q = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/q.txt", company="A", title="T")
    assert runs.cancel_run(conn, q) == "canceled" and runs.cancel_run(conn, q) is None
    r = runs.create_run(conn, kind="apply", inbox_relpath="jobs/inbox/r.txt", company="A", title="T")
    runs.claim_next(conn)
    assert not runs.cancel_requested(conn, r)
    assert runs.cancel_run(conn, r) == "stopping" and runs.cancel_requested(conn, r)
    assert runs.cancel_run(conn, 999) is None
