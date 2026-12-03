"""python -m jobhub.resume load: the import and emergency path."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobarr import plugins, profile, resume as cli
from jobarr import resume_store as rs
from jobarr import runs
from tests.conftest import with_adapter
from tests.resume_fakes import JORDAN, SAMPLE_FOOTER_ALIAS, make_runner, sample_marked, sample_unmarked

FIXTURE = Path(__file__).parent / "fixtures" / "master.tex"


@pytest.fixture
def repo(cfg) -> Path:
    r = Path(cfg.repo_path)
    (r / "resume").mkdir(parents=True, exist_ok=True)
    (r / "resume" / "footer.png").write_bytes(b"png")
    return r


def live(cfg):
    c = runs.connect(cfg.runs.runs_db)
    try:
        return rs.live(c)
    finally:
        c.close()


def test_load_import_first_version(cfg, repo, capsys):
    code = cli.main(["load", str(FIXTURE), "--source", "import", "--note", "Imported from jobHunt"],
                    runner=make_runner(pages=3), cfg=cfg)
    assert code == 0
    v = live(cfg)
    assert v["source"] == "import" and v["note"] == "Imported from jobHunt"
    assert v["content"] == FIXTURE.read_text(encoding="utf-8")
    d = rs.artifact_dir(rs.resume_dir(cfg), "versions", v["id"])
    assert (d / "resume.pdf").is_file() and (d / "page-1.png").is_file()
    assert f"loaded v{v['id']} (3 pages)" in capsys.readouterr().out


def test_load_compiles_with_the_configured_plugin_footer_alias(cfg, repo):
    cfg = with_adapter(cfg, "badge", f"footer_aliases = {(SAMPLE_FOOTER_ALIAS,)!r}")
    plugins.reset()  # the CLI starts in a fresh process
    image = profile.footer_path(cfg)
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"png")
    source = repo / "import.tex"
    source.write_text(sample_unmarked(), encoding="utf-8")
    inner = make_runner()

    def compile_with_alias(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            source = Path(argv[-1])
            assert f"{{{SAMPLE_FOOTER_ALIAS}}}" in source.read_text(encoding="utf-8")
            assert source.with_name(SAMPLE_FOOTER_ALIAS).read_bytes() == b"png"
        return inner(argv, timeout=timeout, cwd=cwd)

    assert cli.main(["load", str(source)], runner=compile_with_alias, cfg=cfg) == 0


def test_load_second_is_dev_with_parent(cfg, repo):
    assert cli.main(["load", str(FIXTURE)], runner=make_runner(), cfg=cfg) == 0
    first = live(cfg)["id"]
    assert cli.main(["load", str(FIXTURE)], runner=make_runner(), cfg=cfg) == 0
    v = live(cfg)
    assert v["source"] == "dev" and v["parent_id"] == first


def test_load_failing_gate_changes_nothing(cfg, repo, capsys):
    code = cli.main(["load", str(FIXTURE)], runner=make_runner(compile_ok=False), cfg=cfg)
    assert code == 1
    assert live(cfg) is None
    assert "Doesn't compile" in capsys.readouterr().out


def test_load_bad_args(cfg):
    assert cli.main([], cfg=cfg) == 2
    assert cli.main(["load"], cfg=cfg) == 2
    assert cli.main(["load", "x.tex", "--source", "claude"], cfg=cfg) == 2


# ---------------------------------------------------------------- mark-blocks
def setup_live(cfg, *, profile_saved=True, footer=True, content=None):
    c = runs.connect(cfg.runs.runs_db)
    try:
        if profile_saved:
            profile.save(c, JORDAN)
        if footer:
            f = profile.footer_path(cfg)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"png")
        rs.add_version(c, content or sample_unmarked(), source="import", note="", expected_live=None)
    finally:
        c.close()


def test_mark_blocks_cli_adds_a_version(cfg, capsys):
    setup_live(cfg)
    assert cli.main(["mark-blocks"], runner=make_runner(pages=3), cfg=cfg) == 0
    v = live(cfg)
    assert v["source"] == "blocks" and v["note"] == "Marked the header and footer blocks"
    assert v["parent_id"] == 1 and v["id"] == 2
    assert v["content"].count("% jobhub:") == 4 and "footer.png" in v["content"]
    d = rs.artifact_dir(rs.resume_dir(cfg), "versions", v["id"])
    assert (d / "resume.pdf").is_file()
    assert "marked v2 (3 pages)" in capsys.readouterr().out


def test_mark_blocks_cli_compiles_the_profile_text(cfg):
    setup_live(cfg)
    seen = []
    inner = make_runner()

    def spy(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            seen.append(Path(argv[-1]).read_text(encoding="utf-8"))
        return inner(argv, timeout=timeout, cwd=cwd)

    assert cli.main(["mark-blocks"], runner=spy, cfg=cfg) == 0
    assert "Jordan Avery" in seen[0] and "Old Name" not in seen[0] and "footer.png" in seen[0]


def test_mark_blocks_cli_is_idempotent(cfg, capsys):
    setup_live(cfg)
    assert cli.main(["mark-blocks"], runner=make_runner(), cfg=cfg) == 0
    capsys.readouterr()
    assert cli.main(["mark-blocks"], runner=make_runner(), cfg=cfg) == 0
    assert "already marked (v2)" in capsys.readouterr().out
    assert live(cfg)["id"] == 2


def test_mark_blocks_cli_needs_a_profile(cfg, capsys):
    setup_live(cfg, profile_saved=False)
    assert cli.main(["mark-blocks"], runner=make_runner(), cfg=cfg) == 1
    assert "Fill in the Profile first." in capsys.readouterr().out
    assert live(cfg)["id"] == 1


def test_mark_blocks_cli_needs_the_footer_image_or_no_footer(cfg, capsys):
    setup_live(cfg, footer=False)
    assert cli.main(["mark-blocks"], runner=make_runner(), cfg=cfg) == 1
    assert ("Upload the footer image on the Profile page first, or run again with --no-footer."
            in capsys.readouterr().out)
    assert live(cfg)["id"] == 1
    seen = []
    inner = make_runner()

    def spy(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            seen.append(Path(argv[-1]).read_text(encoding="utf-8"))
        return inner(argv, timeout=timeout, cwd=cwd)

    assert cli.main(["mark-blocks", "--no-footer"], runner=spy, cfg=cfg) == 0
    assert live(cfg)["source"] == "blocks" and "includegraphics" not in seen[0]


def test_mark_blocks_cli_no_footer_with_an_image_uploaded(cfg, capsys):
    setup_live(cfg)  # an image is uploaded
    inner = make_runner()
    staged = []

    def spy(argv, *, timeout, cwd=None):
        if argv[0] == "tectonic":
            staged.append((Path(argv[-1]).parent / "footer.png").exists())
        if argv[0] == "pdfimages":  # a PDF with no footer image: the gate must not expect one
            return type("P", (), {"returncode": 0, "stdout": "page num type\n", "stderr": ""})()
        return inner(argv, timeout=timeout, cwd=cwd)

    assert cli.main(["mark-blocks", "--no-footer"], runner=spy, cfg=cfg) == 0
    assert live(cfg)["source"] == "blocks" and staged == [False]


def test_mark_blocks_cli_failing_gate_adds_nothing(cfg, capsys):
    setup_live(cfg)
    assert cli.main(["mark-blocks"], runner=make_runner(compile_ok=False), cfg=cfg) == 1
    assert "Doesn't compile" in capsys.readouterr().out
    assert live(cfg)["id"] == 1


def test_mark_blocks_cli_prints_the_marker_problem(cfg, capsys):
    setup_live(cfg, content=sample_unmarked().replace("\\fancyfoot[L]", "%"))
    assert cli.main(["mark-blocks"], runner=make_runner(), cfg=cfg) == 1
    assert "Can't find the footer line" in capsys.readouterr().out
    assert live(cfg)["id"] == 1


def test_mark_blocks_cli_leaves_a_marked_import_alone(cfg, capsys):
    setup_live(cfg, content=sample_marked())
    assert cli.main(["mark-blocks"], runner=make_runner(), cfg=cfg) == 0
    assert "already marked (v1)" in capsys.readouterr().out
