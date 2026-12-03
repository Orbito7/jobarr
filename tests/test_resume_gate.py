"""resume_gate: the check gate a draft must pass before Approve."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from jobarr import resume_gate as rg
from jobarr import resume_tex as rt
from tests.conftest import with_adapter
from tests.resume_fakes import SAMPLE_FOOTER_ALIAS, make_runner, sample_marked

FIXTURE = Path(__file__).parent / "fixtures" / "master.tex"
MASTER = FIXTURE.read_text(encoding="utf-8")
BUZZ_LAST = "\\item Entered crew notes into the county road condition log"
NEW = "\\item Set out traffic control for two culvert replacements on county roads."


def with_bullet(text: str = MASTER) -> str:
    i = text.index(BUZZ_LAST)
    j = text.index("\n", i) + 1
    return text[:j] + NEW + "\n" + text[j:]


@pytest.fixture
def footer(tmp_path) -> Path:
    p = tmp_path / "image.png"
    p.write_bytes(b"png")
    return p


def gate(content, png, out, *, base=MASTER, unlocked=False, **kw):
    runner = make_runner(**kw)
    res = rg.run_gate(content, base_content=base, unlocked=unlocked, footer_png=png,
                      out_dir=out, runner=runner)
    return res, runner


def test_gate_ok_locked(footer, tmp_path):
    out = tmp_path / "out"
    res, runner = gate(with_bullet(), footer, out,
                       page_text={2: "  •  Set out traffic control for two culvert\n"})
    assert res["ok"] is True, res
    assert res["problems"] == []
    assert res["compiles"] and res["pages"] == 3 and res["footer"] and res["tagged"]
    assert res["changed_pages"] == [2] and res["page_images"] == 3
    assert res["layout_changed"] is False
    assert (out / "resume.pdf").is_file()
    assert sorted(p.name for p in out.glob("page-*.png")) == ["page-1.png", "page-2.png", "page-3.png"]
    tect = next(a for a in runner.calls if a[0] == "tectonic")
    assert "--untrusted" in tect and "--only-cached" in tect
    assert runner.seen_dirs == [["footer.png", "resume.tex"]]


def test_gate_stages_the_plugin_footer_alias(cfg, footer, tmp_path):
    with_adapter(cfg, "badge", f"footer_aliases = {(SAMPLE_FOOTER_ALIAS,)!r}")
    legacy = MASTER.replace("footer.png", SAMPLE_FOOTER_ALIAS)
    res, runner = gate(legacy, footer, tmp_path / "out", base=legacy, unlocked=True)
    assert res["ok"] is True
    assert runner.seen_dirs == [sorted([SAMPLE_FOOTER_ALIAS, "footer.png", "resume.tex"])]


def test_gate_unpadded_page_names(footer, tmp_path):
    out = tmp_path / "out"
    res, _ = gate(with_bullet(), footer, out, pages=11)
    assert res["page_images"] == 11
    assert (out / "page-1.png").is_file() and (out / "page-11.png").is_file()
    assert not (out / "page-01.png").exists()


def test_gate_changed_pages_default_to_first(footer, tmp_path):
    res, _ = gate(with_bullet(), footer, tmp_path / "out")
    assert res["changed_pages"] == [1]


def test_gate_allowlist_stops_before_compile(footer, tmp_path):
    bad = MASTER.replace(BUZZ_LAST, "\\item \\input{/etc/passwd} " + BUZZ_LAST[6:])
    res, runner = gate(bad, footer, tmp_path / "out")
    assert res["ok"] is False and res["compiles"] is False
    assert any("\\input" in p for p in res["problems"])
    assert not any(a[0] == "tectonic" for a in runner.calls)


def test_gate_unlocked_skips_allowlist_and_flags_layout(footer, tmp_path):
    changed = MASTER.replace("\\begin{document}", "\\fontsize{9}{10}\\selectfont\n\\begin{document}")
    res, runner = gate(changed, footer, tmp_path / "out", unlocked=True)
    assert res["ok"] is True, res
    assert res["layout_changed"] is True
    res2, _ = gate(MASTER.replace(BUZZ_LAST, "\\fontsize{9}{10} " + BUZZ_LAST), footer,
                   tmp_path / "o2", unlocked=True)
    assert res2["ok"] is True and res2["layout_changed"] is False


def test_gate_unlocked_unsplittable_is_a_problem(footer, tmp_path):
    res, _ = gate("\\documentclass{article}\n\\begin{document}hi\\end{document}\n", footer,
                  tmp_path / "out", unlocked=True)
    assert res["ok"] is False
    assert res["problems"] == ["Can't find \\section or \\end{document}."]


def test_gate_untagged_bullet(footer, tmp_path):
    res, runner = gate(MASTER.replace("% --- Field survey\n", ""), footer,
                       tmp_path / "out")
    assert res["tagged"] is False and res["ok"] is False
    assert res["problems"] == ["Bullet with no role comment under Fairhaven County Roads Department"]
    assert not any(a[0] == "tectonic" for a in runner.calls)


def test_gate_compile_error_message(footer, tmp_path):
    res, _ = gate(with_bullet(), footer, tmp_path / "out", compile_ok=False)
    assert res["ok"] is False and res["compiles"] is False
    assert res["problems"] == ["Doesn't compile: error: resume.tex:12: Undefined control sequence"]


def test_gate_no_footer(footer, tmp_path):
    res, _ = gate(with_bullet(), footer, tmp_path / "out", footer=False)
    assert res["ok"] is False and res["footer"] is False
    assert res["problems"] == ["The footer image is missing on page 1."]


def test_gate_timeout(footer, tmp_path):
    res, _ = gate(with_bullet(), footer, tmp_path / "out", timeout_on="tectonic")
    assert res["problems"] == ["Compiling took too long (over 90 s)."]


def test_gate_missing_tool(footer, tmp_path):
    res, _ = gate(with_bullet(), footer, tmp_path / "out", missing="pdftoppm")
    assert res["ok"] is False
    assert res["problems"] == ["pdftoppm isn't installed on the worker."]


def test_gate_size(footer, tmp_path):
    res, _ = gate(MASTER.replace(BUZZ_LAST, "\\item " + "a" * 1_000_001), footer, tmp_path / "out")
    assert res["problems"] == ["The resume is over 1 MB."]


def test_gate_clears_old_artifacts(footer, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "page-9.png").write_bytes(b"old")
    gate(with_bullet(), footer, out)
    assert not (out / "page-9.png").exists()


def test_default_runner_kills_group():
    t = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        rg.default_runner(["sh", "-c", "sleep 30 & sleep 30"], timeout=0.5)
    assert time.monotonic() - t < 3


def test_default_runner_output():
    p = rg.default_runner(["sh", "-c", "echo hi; echo err >&2; exit 3"], timeout=5)
    assert p.returncode == 3 and p.stdout == "hi\n" and p.stderr == "err\n"


def test_gate_locked_text_before_first_section_is_checked(footer, tmp_path):
    """A body that starts with code before its first \\section must not slip into the
    'locked' prefix when the spliced file is split again."""
    prefix, body, suffix = rt.split(MASTER)
    sneaky = prefix + "\\input{/etc/passwd}\n" + body + suffix
    res, runner = gate(sneaky, footer, tmp_path / "out")
    assert res["ok"] is False
    assert any("\\input" in p for p in res["problems"]), res["problems"]
    assert not any(a[0] == "tectonic" for a in runner.calls)


def test_gate_locked_changed_header_rejected(footer, tmp_path):
    changed = MASTER.replace("Morgan Reyes", "Someone Else")
    res, _ = gate(changed, footer, tmp_path / "out")
    assert res["ok"] is False
    assert res["problems"] == ["The preamble and header are locked; Unlock layout to change them."]


def test_gate_locked_text_above_first_section_rejected(footer, tmp_path):
    """Plain text above the body's first \\section would become part of the locked header."""
    prefix, body, suffix = rt.split(MASTER)
    res, runner = gate(prefix + "Extra words up here\n" + body + suffix, footer, tmp_path / "out")
    assert res["ok"] is False
    assert res["problems"] == ["Start the text at the first \\section."]
    assert not any(a[0] == "tectonic" for a in runner.calls)
    # blank lines and comments up there are fine
    res, _ = gate(prefix + "\n% note\n" + body + suffix, footer, tmp_path / "o2")
    assert res["ok"] is True, res


def test_gate_footer_none_needs_no_image(footer, tmp_path):
    res, runner = gate(with_bullet(), None, tmp_path / "out", footer=False)
    assert res["ok"] is True and res["footer"] is True, res
    assert runner.seen_dirs == [["resume.tex"]]


def test_gate_footer_path_without_page1_image_fails(footer, tmp_path):
    res, _ = gate(with_bullet(), footer, tmp_path / "out", footer=False)
    assert res["ok"] is False and res["problems"] == ["The footer image is missing on page 1."]


def test_gate_unlocked_must_keep_the_blocks(footer, tmp_path):
    base = sample_marked()
    dropped = base.replace(rt.HEADER_BEGIN + "\n", "")
    res, runner = gate(dropped, footer, tmp_path / "out", base=base, unlocked=True)
    assert res["ok"] is False
    assert res["problems"] == ["Keep the two resume marker blocks (`% jobhub:header` and "
                               "`% jobhub:footer`); Jobarr fills them in."]
    assert not any(a[0] == "tectonic" for a in runner.calls)
    res, _ = gate(base.replace("Python, TeX", "Python"), footer, tmp_path / "o2", base=base,
                  unlocked=True)
    assert res["ok"] is True, res


def test_gate_locked_header_block_change_is_locked(footer, tmp_path):
    base = sample_marked()
    res, _ = gate(base.replace("Jordan Avery", "Someone Else"), footer, tmp_path / "out", base=base)
    assert res["ok"] is False and res["problems"] == [rg.LOCKED]


def test_gate_locked_body_cannot_fake_or_add_a_marker(footer, tmp_path):
    base = sample_marked()
    prefix, body, suffix = rt.split(base)
    # a base with blocks and a locked draft that is itself unmarked cannot happen via prefix,
    # so the draft here duplicates a marker in the body instead
    res, runner = gate(prefix + rt.HEADER_BEGIN + "\n" + body + suffix, footer, tmp_path / "out",
                       base=base)
    assert res["ok"] is False
    assert res["problems"] == [rg.NEED_BLOCKS]
    assert not any(a[0] == "tectonic" for a in runner.calls)


WORKFLOW = Path(__file__).resolve().parent.parent / "workflow"


def test_gate_refuses_a_master_the_tailoring_check_would_refuse(footer, tmp_path):
    bad = MASTER.replace("\\begin{document}",
                         "\\begin{document}\n\\href{https://x.dev/?ref=/home}{x}", 1)
    runner = make_runner()
    res = rg.run_gate(bad, base_content=MASTER, unlocked=True, footer_png=footer,
                      out_dir=tmp_path / "o", runner=runner, repo_path=WORKFLOW)
    assert res["ok"] is False and runner.calls == []
    assert any(": line " in p and "path" in p for p in res["problems"])


def test_gate_passes_the_fixture_master_with_the_tailoring_check(footer, tmp_path):
    runner = make_runner()
    res = rg.run_gate(MASTER, base_content=MASTER, unlocked=False, footer_png=footer,
                      out_dir=tmp_path / "o", runner=runner, repo_path=WORKFLOW)
    assert res["ok"] is True


def test_gate_without_the_script_behaves_as_before(footer, tmp_path):
    bad = MASTER.replace("\\begin{document}",
                         "\\begin{document}\n\\href{https://x.dev/?ref=/home}{x}", 1)
    res = rg.run_gate(bad, base_content=MASTER, unlocked=True, footer_png=footer,
                      out_dir=tmp_path / "o", runner=make_runner(), repo_path=tmp_path / "none")
    assert res["ok"] is True


@pytest.mark.parametrize("cmd", [r"\let\x\relax", r"\NewCommandCopy\a\b", r"\ProvidesExplFile{x}{y}{z}{w}"])
def test_gate_refuses_a_master_with_a_banned_copy_command(footer, tmp_path, cmd):
    bad = MASTER.replace("\\begin{document}", "\\begin{document}\n" + cmd, 1)
    res = rg.run_gate(bad, base_content=MASTER, unlocked=True, footer_png=footer,
                      out_dir=tmp_path / "o", runner=make_runner(), repo_path=WORKFLOW)
    assert res["ok"] is False and any(": line " in p and "not allowed" in p for p in res["problems"])
