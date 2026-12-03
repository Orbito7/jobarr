"""resume_worker.ResumeJobs: the worker's draft thread (check gate, Claude edit)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jobarr import memory, profile, resume_store as rs, resume_tex as rt, resume_worker as rw, runs, worker
from jobarr.resume_import import NO_TEXT, TOO_LONG, clean_text, source_dir
from tests.resume_fakes import JORDAN, make_runner, sample_marked, sample_unmarked

FAKE = str(Path(__file__).parent / "fake_claude_resume.py")
MASTER = (Path(__file__).parent / "fixtures" / "master.tex").read_text(encoding="utf-8")
BUZZ_LAST = "\\item Entered crew notes into the county road condition log"
NEW = "\\item Set out traffic control for two culvert replacements on county roads."


def with_bullet(text: str) -> str:
    i = text.index(BUZZ_LAST)
    j = text.index("\n", i) + 1
    return text[:j] + NEW + "\n" + text[j:]


@pytest.fixture
def conn(cfg):
    repo = Path(cfg.repo_path)
    (repo / "resume").mkdir(parents=True, exist_ok=True)
    (repo / "resume" / "footer.png").write_bytes(b"png")
    c = runs.connect(cfg.runs.runs_db)
    rs.add_version(c, MASTER, source="import", note="", expected_live=None)
    yield c
    c.close()


@pytest.fixture
def pool(cfg):
    return worker.Pool(cfg, claude_bin=FAKE, manual_lock="/nonexistent/lock", timeout_s=30)


@pytest.fixture
def jobs(cfg, pool, monkeypatch):
    monkeypatch.setattr(rw, "manual_session_active", lambda path: False)
    j = rw.ResumeJobs(cfg, claude_bin=FAKE, manual_lock="/nonexistent/lock", pool=pool,
                      runner=make_runner())
    yield j
    j.join(30)


def drain(jobs, conn, limit=10):
    kinds = []
    for _ in range(limit):
        k = jobs.tick(conn)
        jobs.join(30)
        if k is None:
            break
        kinds.append(k)
    return kinds


def claude_draft(conn, request="Add a traffic control bullet", fact_ids=None, unlocked=False):
    return rs.create_draft(conn, mode="claude", request=request, base_version_id=rs.live_id(conn),
                           content=None, fact_ids=fact_ids, layout_unlocked=unlocked, replace=True)


def test_hand_draft_checked_to_ready(cfg, conn, jobs):
    body = rt.split(with_bullet(MASTER))[1]
    did = rs.create_draft(conn, mode="hand", request="", base_version_id=rs.live_id(conn),
                          content=rt.splice(MASTER, body), fact_ids=None, layout_unlocked=False,
                          replace=False)
    assert drain(jobs, conn) == ["check"]
    d = rs.get_draft(conn, did)
    assert d["status"] == "ready", d
    assert d["checked_sha"] == d["sha256"]
    assert json.loads(d["check_json"])["ok"] is True
    assert (rs.artifact_dir(rs.resume_dir(cfg), "drafts", did) / "resume.pdf").is_file()


def test_claude_draft_edit_to_ready(cfg, conn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "edit")
    f1 = memory.add_fact(conn, "cloud", "Set out detours for the county roads crew.", "manual")
    f2 = memory.add_fact(conn, "other", "Likes hiking.", "manual")
    did = claude_draft(conn, fact_ids=[f2, f1, 9999])
    assert drain(jobs, conn) == ["draft", "check"]
    d = rs.get_draft(conn, did)
    assert d["status"] == "ready", d
    assert d["content"] == with_bullet(MASTER)
    summary = json.loads(d["summary_json"])
    assert summary["title"] == "Add a traffic control bullet"
    assert summary["skipped"] == [{"fact_id": f2, "reason": "Not worth a resume line."}]
    folder = Path(cfg.repo_path) / "out" / "resume-drafts" / str(did)
    assert (folder / "request.md").read_text(encoding="utf-8") == "Add a traffic control bullet"
    facts = (folder / "facts.md").read_text(encoding="utf-8").splitlines()
    assert facts == [f"- [m{f2}] Likes hiking.", f"- [m{f1}] Set out detours for the county roads crew."]


def test_claude_noop_fails_with_copy(conn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "noop")
    did = claude_draft(conn)
    drain(jobs, conn)
    d = rs.get_draft(conn, did)
    assert d["status"] == "failed" and d["error"] == "Claude didn't change the resume."
    assert json.loads(d["summary_json"])["title"] == "Add a traffic control bullet"


def test_claude_crash_fails_with_tail(conn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "crash")
    did = claude_draft(conn)
    drain(jobs, conn)
    d = rs.get_draft(conn, did)
    assert d["status"] == "failed" and d["error"] == "claude exited 3: fatal: something broke"


def test_bad_summary_is_ignored(conn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "badsummary")
    did = claude_draft(conn)
    drain(jobs, conn)
    d = rs.get_draft(conn, did)
    assert d["status"] == "ready" and json.loads(d["summary_json"]) == {}


def test_limit_keeps_drafting_with_retry_after(conn, jobs, pool, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "limit")
    did = claude_draft(conn)
    assert drain(jobs, conn) == ["draft"]
    d = rs.get_draft(conn, did)
    assert d["status"] == "drafting" and d["retry_after"] and d["error"] is None
    assert datetime.fromisoformat(d["retry_after"]) > datetime.now(timezone.utc)
    assert pool.limit_until is not None
    assert jobs.tick(conn) is None


def test_checking_runs_during_limit_wait(conn, jobs, pool, monkeypatch):
    pool.limit_until = datetime.now(timezone.utc) + timedelta(hours=1)
    monkeypatch.setattr(rw, "manual_session_active", lambda path: True)
    claude_draft(conn)  # waits
    body = rt.split(with_bullet(MASTER))[1]
    did = rs.create_draft(conn, mode="hand", request="", base_version_id=rs.live_id(conn),
                          content=rt.splice(MASTER, body), fact_ids=None, layout_unlocked=False,
                          replace=True)
    assert drain(jobs, conn) == ["check"]
    assert rs.get_draft(conn, did)["status"] == "ready"


def test_manual_session_holds_claude_drafts(conn, jobs, monkeypatch):
    monkeypatch.setattr(rw, "manual_session_active", lambda path: True)
    claude_draft(conn)
    assert jobs.tick(conn) is None


def test_discard_during_drafting_stays_discarded(conn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "sleep")
    monkeypatch.setenv("FAKE_SLEEP", "1")
    did = claude_draft(conn)
    assert jobs.tick(conn) == "draft"
    assert rs.discard(conn, did)
    jobs.join(30)
    assert drain(jobs, conn) == []
    d = rs.get_draft(conn, did)
    assert d["status"] == "discarded" and d["content"] is None


def test_locked_draft_with_preamble_fails(conn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "preamble")
    did = claude_draft(conn)
    drain(jobs, conn)
    d = rs.get_draft(conn, did)
    assert d["status"] == "failed"
    assert json.loads(d["check_json"])["problems"] == [rt.PASTE_MESSAGE]


def test_unlocked_draft_gets_whole_file(cfg, conn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "edit")
    did = claude_draft(conn, unlocked=True)
    drain(jobs, conn)
    folder = Path(cfg.repo_path) / "out" / "resume-drafts" / str(did)
    assert (folder / "draft.tex").read_text(encoding="utf-8").startswith("% MASTER RESUME BANK")
    assert rs.get_draft(conn, did)["content"] == with_bullet(MASTER)


def test_build_draft_command():
    argv = rw.build_draft_command("claude", "sonnet")
    assert argv[:2] == ["claude", "-p"] and argv[2] == rw.DRAFT_PROMPT
    assert argv[argv.index("--allowedTools") + 1] == "Read Write Edit"
    assert "Bash" in argv[argv.index("--disallowedTools") + 1].split()
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert "--model" not in rw.build_draft_command("claude", "")


def test_resume_commands_deny_home_reads_and_ignore_saved_rules():
    from jobarr import resume_import
    for argv in (rw.build_draft_command("claude", ""), resume_import.build_import_command("claude", "")):
        denied = argv[argv.index("--disallowedTools") + 1]
        assert "Read(//home/**)" in denied and "Read(//data/**)" in denied
        assert argv[argv.index("--setting-sources") + 1] == "project"


def test_draft_run_does_not_pass_jobhub_values_to_claude(conn, jobs, monkeypatch, tmp_path):
    monkeypatch.setenv("JOBHUB_PRIVATE_WEBHOOK", "secret")
    env_out = tmp_path / "env.txt"
    monkeypatch.setenv("FAKE_ENV_OUT", str(env_out))
    monkeypatch.setenv("FAKE_RESUME_MODE", "edit")
    claude_draft(conn)
    drain(jobs, conn)
    keys = env_out.read_text().split()
    assert "PATH" in keys and "JOBHUB_PRIVATE_WEBHOOK" not in keys


def test_recover_clears_retry_after(conn):
    did = claude_draft(conn)
    rs.set_draft(conn, did, expect_status="drafting", retry_after="2099-01-01T00:00:00+00:00")
    assert rs.recover(conn) == 1


def test_worker_main_ticks_resume_jobs(cfg, conn, monkeypatch):
    ticks = []
    monkeypatch.setattr(worker, "load_config", lambda: cfg)
    monkeypatch.setattr(rw.ResumeJobs, "tick", lambda self, c: ticks.append(1))
    monkeypatch.setattr(worker.signal, "signal", lambda *a: None)

    def stop(seconds):
        worker._stop = True

    monkeypatch.setattr(worker, "_sleep", stop)
    monkeypatch.setattr(worker, "_stop", False)
    did = claude_draft(conn)
    rs.set_draft(conn, did, expect_status="drafting", retry_after="2099-01-01T00:00:00+00:00")
    worker.main([])
    assert ticks == [1]
    assert rs.get_draft(conn, did)["retry_after"] is None  # recover() ran at start


def test_tick_runs_due_backup(cfg, conn, pool, monkeypatch, tmp_path):
    import dataclasses
    import subprocess as sp
    remote = tmp_path / "remote.git"
    sp.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    c = dataclasses.replace(cfg, runs=dataclasses.replace(cfg.runs, backup_remote=str(remote)))
    monkeypatch.setattr(rw, "manual_session_active", lambda path: False)
    j = rw.ResumeJobs(c, claude_bin=FAKE, manual_lock="/x", pool=pool, runner=make_runner())
    assert drain(j, conn) == ["backup"]
    out = sp.run(["git", "--git-dir", str(remote), "log", "--format=%s", "main"],
                 capture_output=True, text=True, check=True).stdout
    assert out.startswith("v1 · import")


def test_discard_kills_running_claude(conn, jobs, monkeypatch):
    """A discarded draft's Claude run is stopped, so the next job (a by-hand check) isn't
    stuck behind it for the whole run timeout."""
    import time
    monkeypatch.setattr(rw, "STATUS_POLL_S", 0.2)
    monkeypatch.setenv("FAKE_RESUME_MODE", "sleep")
    monkeypatch.setenv("FAKE_SLEEP", "30")
    did = claude_draft(conn)
    assert jobs.tick(conn) == "draft"
    time.sleep(0.5)
    t = time.monotonic()
    assert rs.discard(conn, did)
    jobs.join(15)
    assert not jobs.busy()
    assert time.monotonic() - t < 12
    assert rs.get_draft(conn, did)["status"] == "discarded"


def test_summary_accepts_m_prefixed_and_string_ids(tmp_path):
    (tmp_path / "summary.json").write_text(json.dumps({"title": "t", "skipped": [
        {"fact_id": "m12", "reason": "a"}, {"fact_id": "7", "reason": "b"},
        {"fact_id": 3, "reason": "c"}, {"fact_id": "x", "reason": "d"}, {"fact_id": True, "reason": "e"}]}))
    assert rw._summary(tmp_path)["skipped"] == [
        {"fact_id": 12, "reason": "a"}, {"fact_id": 7, "reason": "b"}, {"fact_id": 3, "reason": "c"}]


def test_prompt_shows_integer_fact_id():
    assert '"fact_id": 12' in rw.DRAFT_PROMPT


# ---------------------------------------------------------------- Profile-filled text
def tex_spy(inner):
    """A runner that records the resume.tex each compile sees."""
    seen = []

    def run(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            seen.append(Path(argv[-1]).read_text(encoding="utf-8"))
        return inner(argv, timeout=timeout, cwd=cwd)

    run.seen = seen
    return run


@pytest.fixture
def pconn(cfg):
    """A DB with a Profile for the made-up person, a footer image, and a marked live version."""
    Path(cfg.repo_path, "resume").mkdir(parents=True, exist_ok=True)
    footer = profile.footer_path(cfg)
    footer.parent.mkdir(parents=True, exist_ok=True)
    footer.write_bytes(b"png")
    c = runs.connect(cfg.runs.runs_db)
    profile.save(c, JORDAN)
    rs.add_version(c, sample_marked(), source="import", note="", expected_live=None)
    yield c
    c.close()


def test_filled_uses_the_profile(cfg, pconn):
    text = sample_marked()
    assert "Jordan Avery" in rw.filled(pconn, cfg, text)
    profile.save(pconn, {**JORDAN, "full_name": "Casey Lee"})
    out = rw.filled(pconn, cfg, text)
    assert "Casey Lee" in out and "Jordan Avery" not in out


def test_filled_footer_follows_the_image(cfg, pconn):
    text = sample_marked()
    assert rt.FOOTER_LINE in rw.filled(pconn, cfg, text)
    assert rt.FOOTER_LINE not in rw.filled(pconn, cfg, text, footer=False)
    profile.footer_path(cfg).unlink()
    assert rt.FOOTER_LINE not in rw.filled(pconn, cfg, text)


def test_filled_without_a_profile_returns_content(cfg, tmp_path):
    c = runs.connect(cfg.runs.runs_db)
    text = sample_marked()
    assert rw.filled(c, cfg, text) == text
    c.close()


def test_filled_leaves_an_unmarked_version_alone(cfg, pconn):
    text = sample_unmarked()
    assert rw.filled(pconn, cfg, text) == text


def test_check_gates_the_filled_text(cfg, pconn, pool, monkeypatch):
    monkeypatch.setattr(rw, "manual_session_active", lambda path: False)
    spy = tex_spy(make_runner())
    j = rw.ResumeJobs(cfg, claude_bin=FAKE, manual_lock="/x", pool=pool, runner=spy)
    stale = sample_marked().replace("Jordan Avery", "Someone Else")
    did = rs.create_draft(pconn, mode="hand", request="", base_version_id=rs.live_id(pconn),
                          content=stale, fact_ids=None, layout_unlocked=False, replace=True)
    drain(j, pconn)
    assert rs.get_draft(pconn, did)["status"] == "ready"
    assert "Jordan Avery" in spy.seen[0] and "Someone Else" not in spy.seen[0]


def test_check_still_gates_an_unmarked_version(cfg, pconn, pool, monkeypatch):
    monkeypatch.setattr(rw, "manual_session_active", lambda path: False)
    spy = tex_spy(make_runner())
    j = rw.ResumeJobs(cfg, claude_bin=FAKE, manual_lock="/x", pool=pool, runner=spy)
    old = sample_unmarked()
    vid = rs.add_version(pconn, old, source="dev", note="", expected_live=rs.live_id(pconn))
    did = rs.create_draft(pconn, mode="hand", request="", base_version_id=vid,
                          content=old.replace("Python, TeX", "Python, TeX, Go"), fact_ids=None,
                          layout_unlocked=False, replace=True)
    drain(j, pconn)
    assert rs.get_draft(pconn, did)["status"] == "ready"
    assert "Old Name" in spy.seen[0]


def refresh_jobs(cfg, pool, monkeypatch, runner):
    monkeypatch.setattr(rw, "manual_session_active", lambda path: False)
    return rw.ResumeJobs(cfg, claude_bin=FAKE, manual_lock="/x", pool=pool, runner=runner)


def test_refresh_rebuilds_the_live_pdf_once(cfg, pconn, pool, monkeypatch):
    spy = tex_spy(make_runner(pages=2))
    j = refresh_jobs(cfg, pool, monkeypatch, spy)
    assert drain(j, pconn) == []  # no key, nothing to do
    profile.save(pconn, {**JORDAN, "full_name": "Casey Lee"})
    from jobarr import settings
    settings.set_value(pconn, profile.REFRESH_KEY, "1")
    assert drain(j, pconn) == ["refresh"]
    assert settings.get_value(pconn, profile.REFRESH_KEY) is None
    assert "Casey Lee" in spy.seen[0]
    d = rs.artifact_dir(rs.resume_dir(cfg), "versions", rs.live_id(pconn))
    assert (d / "resume.pdf").is_file() and (d / "page-2.png").is_file()
    assert drain(j, pconn) == []


def test_refresh_failure_keeps_the_old_pdf(cfg, pconn, pool, monkeypatch):
    from jobarr import settings
    d = rs.artifact_dir(rs.resume_dir(cfg), "versions", rs.live_id(pconn))
    d.mkdir(parents=True)
    (d / "resume.pdf").write_bytes(b"old pdf")
    j = refresh_jobs(cfg, pool, monkeypatch, make_runner(compile_ok=False))
    settings.set_value(pconn, profile.REFRESH_KEY, "1")
    assert drain(j, pconn) == ["refresh"]
    assert (d / "resume.pdf").read_bytes() == b"old pdf"
    assert settings.get_value(pconn, profile.REFRESH_KEY) is None
    assert not (rs.resume_dir(cfg) / "versions" / ".refresh").exists()


def test_draft_prompt_names_no_one_and_guards_the_markers():
    p = rw.DRAFT_PROMPT
    assert p.startswith("You are editing the candidate's master resume bank.")
    assert rt.HEADER_BEGIN in p and rt.HEADER_END in p
    assert rt.FOOTER_BEGIN not in p  # the footer markers are covered by "the two footer markers"
    assert "Never edit the lines between" in p and "jobhub fills them" in p


# ---------------------------------------------------------------- import run
TEMPLATE = (Path(__file__).parent.parent / "workflow" / "resume" / "template.tex").read_text(encoding="utf-8")
LONG_TEXT = ("Jordan Avery\n" + "Built a status page for form delivery failures. " * 12).strip()


@pytest.fixture
def tconn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    rs.seed_template(c, TEMPLATE)
    yield c
    c.close()


def import_draft(cfg, conn, *, pdf=None, text=None):
    did = rs.create_draft(conn, mode="import", request="", base_version_id=rs.live_id(conn),
                          content=None, fact_ids=None, layout_unlocked=False, replace=True, hold=True)
    src = source_dir(cfg, did)
    src.mkdir(parents=True)
    if pdf is not None:
        (src / "source.pdf").write_bytes(pdf)
    else:
        (src / "source.txt").write_text(text, encoding="utf-8")
    assert rs.set_draft(conn, did, expect_status="ready", status="drafting")
    return did


def claude_ran(cfg, did):
    return (Path(cfg.runs.runs_dir) / f"resume-draft-{did}.jsonl").exists()


def test_pdf_text_is_extracted_first(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import")
    inner = make_runner()
    raw = LONG_TEXT + "\n\n\n\n\x0cmore"

    def run(argv, *, timeout, cwd=None):
        if argv[0] == "pdftotext":
            return subprocess.CompletedProcess(argv, 0, stdout=raw, stderr="")
        return inner(argv, timeout=timeout, cwd=cwd)
    jobs.runner = run
    did = import_draft(cfg, tconn, pdf=b"%PDF-fake")
    drain(jobs, tconn)
    assert rs.get_draft(tconn, did)["status"] == "ready", rs.get_draft(tconn, did)
    folder = Path(cfg.repo_path) / "out" / "resume-drafts" / str(did)
    assert sorted(p.name for p in folder.iterdir()) == ["draft.tex", "source.txt", "summary.json"]
    assert (folder / "source.txt").read_text(encoding="utf-8") == clean_text(raw)
    assert (source_dir(cfg, did) / "source.txt").is_file()
    assert any(c[0] == "tectonic" for c in inner.calls)  # the gate ran after the import


def test_pdftotext_argv(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import")
    seen = []

    def run(argv, *, timeout, cwd=None):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout=LONG_TEXT, stderr="")
    jobs.runner = run
    did = import_draft(cfg, tconn, pdf=b"%PDF-fake")
    jobs.tick(tconn)
    jobs.join(30)
    assert seen[0] == ["pdftotext", "-layout", str(source_dir(cfg, did) / "source.pdf"), "-"]


def test_scanned_pdf_fails_before_claude(cfg, tconn, jobs):
    did = import_draft(cfg, tconn, pdf=b"%PDF-fake")
    jobs.runner = lambda argv, *, timeout, cwd=None: subprocess.CompletedProcess(argv, 0, stdout=" \n\x0c ", stderr="")
    drain(jobs, tconn)
    d = rs.get_draft(tconn, did)
    assert d["status"] == "failed" and d["error"] == NO_TEXT and not claude_ran(cfg, did)


def test_long_extracted_text_fails_before_claude(cfg, tconn, jobs):
    did = import_draft(cfg, tconn, pdf=b"%PDF-fake")
    jobs.runner = lambda argv, *, timeout, cwd=None: subprocess.CompletedProcess(
        argv, 0, stdout="x" * 60_001, stderr="")
    drain(jobs, tconn)
    d = rs.get_draft(tconn, did)
    assert d["status"] == "failed" and d["error"] == TOO_LONG and not claude_ran(cfg, did)


def test_missing_pdftotext(cfg, tconn, jobs):
    did = import_draft(cfg, tconn, pdf=b"%PDF-fake")
    jobs.runner = make_runner(missing="pdftotext")
    drain(jobs, tconn)
    d = rs.get_draft(tconn, did)
    assert d["status"] == "failed" and d["error"] == "pdftotext isn't installed on the worker."
    assert not claude_ran(cfg, did)


def test_import_stores_body_details_and_skipped(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import")
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    assert drain(jobs, tconn) == ["draft", "check"]
    d = rs.get_draft(tconn, did)
    assert d["status"] == "ready", d
    assert "Built a status page that reports form delivery failures." in d["content"]
    assert d["content"].startswith(rt.split(TEMPLATE)[0])
    assert json.loads(d["details_json"]) == {
        "full_name": "Jordan Avery", "short_name": "Jordan", "email": "jordan.avery@example.com",
        "phone": "555-010-0199", "signoff": "", "links": ["https://example.com"]}
    summary = json.loads(d["summary_json"])
    assert summary["title"] == "Imported a resume"
    assert summary["skipped"] == [{"text": "Hobbies: hiking", "reason": "No place for it."}]
    assert "details" not in summary


def test_import_folder_holds_template_body_and_source(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "noop")
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    drain(jobs, tconn)
    folder = Path(cfg.repo_path) / "out" / "resume-drafts" / str(did)
    assert (folder / "draft.tex").read_text(encoding="utf-8") == rt.split(TEMPLATE)[1]
    assert (folder / "source.txt").read_text(encoding="utf-8") == clean_text(LONG_TEXT)
    assert not (folder / "request.md").exists()


def test_unchanged_import_fails(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "noop")
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    drain(jobs, tconn)
    d = rs.get_draft(tconn, did)
    assert d["status"] == "failed" and d["error"] == rw.NO_CHANGE


def test_import_limit_keeps_drafting(cfg, tconn, jobs, pool, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "limit")
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    assert drain(jobs, tconn) == ["draft"]
    d = rs.get_draft(tconn, did)
    assert d["status"] == "drafting" and d["retry_after"]


def test_import_missing_source_fails_plainly(cfg, tconn, jobs):
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    (source_dir(cfg, did) / "source.txt").unlink()
    drain(jobs, tconn)
    d = rs.get_draft(tconn, did)
    assert d["status"] == "failed" and d["error"] and not claude_ran(cfg, did)


def test_gate_sees_the_proposed_name_in_the_header(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import")
    texts = []
    inner = make_runner()

    def run(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            texts.append(Path(argv[-1]).read_text(encoding="utf-8"))
        return inner(argv, timeout=timeout, cwd=cwd)
    jobs.runner = run
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    drain(jobs, tconn)
    assert texts and all("Jordan Avery" in t and "Your Name" not in t for t in texts)
    assert "Jordan Avery" not in rs.get_draft(tconn, did)["content"]


def test_gate_runs_with_empty_details(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import_empty")
    texts = []
    inner = make_runner()

    def run(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            texts.append(Path(argv[-1]).read_text(encoding="utf-8"))
        return inner(argv, timeout=timeout, cwd=cwd)
    jobs.runner = run
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    drain(jobs, tconn)
    assert rs.get_draft(tconn, did)["status"] == "ready"
    assert texts and all("Your Name" in t for t in texts)


def test_import_details_drive_the_header_even_with_a_saved_profile(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import")
    profile.save(tconn, {**JORDAN, "full_name": "Casey Rowe", "short_name": "Casey"})
    texts = []
    inner = make_runner()

    def run(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            texts.append(Path(argv[-1]).read_text(encoding="utf-8"))
        return inner(argv, timeout=timeout, cwd=cwd)
    jobs.runner = run
    import_draft(cfg, tconn, text=LONG_TEXT)
    drain(jobs, tconn)
    assert texts and all("Jordan Avery" in t and "Casey Rowe" not in t for t in texts)


def test_import_that_leaves_example_text_fails(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import_examples")
    did = import_draft(cfg, tconn, text=LONG_TEXT)
    drain(jobs, tconn)
    d = rs.get_draft(tconn, did)
    assert d["status"] == "failed" and d["error"] == "The draft still has example text in it. Try again."
    assert d["content"] is None


def test_import_details_are_stored_in_the_same_write_as_checking(cfg, tconn, jobs, monkeypatch):
    monkeypatch.setenv("FAKE_RESUME_MODE", "import")
    calls = []
    real = rs.set_draft

    def spy(conn, did, **fields):
        calls.append(fields)
        return real(conn, did, **fields)
    monkeypatch.setattr(rs, "set_draft", spy)
    import_draft(cfg, tconn, text=LONG_TEXT)
    drain(jobs, tconn)
    flip = [c for c in calls if c.get("status") == "checking"]
    assert flip and "Jordan Avery" in flip[0]["details_json"]
