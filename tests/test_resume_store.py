"""resume_store: versions, the live pointer, drafts, and the Approve/Undo compare-and-swaps."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobarr import resume_store as rs
from jobarr import resume_tex as rt
from jobarr import runs, settings
from jobarr.config import load_config

V1 = "\\begin{document}\n\\section{A}\n\\item one\n\\end{document}\n"
V2 = V1.replace("one", "two")
V3 = V1.replace("one", "three")


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


@pytest.fixture
def root(cfg) -> Path:
    return rs.resume_dir(cfg)


def ready_draft(conn, base: int, content: str = V2, ok: bool = True) -> int:
    did = rs.create_draft(conn, mode="claude", request="Make it two\nmore", base_version_id=base,
                          content=None, fact_ids=None, layout_unlocked=False, replace=False)
    assert rs.set_draft(conn, did, expect_status="drafting", status="checking", content=content)
    assert rs.set_draft(conn, did, expect_status="checking", status="ready",
                        check_json=json.dumps({"ok": ok}), checked_sha=rt.sha(content))
    return did


def test_resume_dir_default(cfg):
    assert rs.resume_dir(cfg) == Path(cfg.runs.runs_dir).parent / "resume"


def test_config_resume_keys(tmp_path):
    src = (Path(__file__).resolve().parents[1] / "config.yml").read_text()
    head = src.split("\njobarr:")[0]
    p = tmp_path / "c.yml"
    p.write_text(head + "\njobarr: {runs_db: x, runs_dir: y, resume_dir: /r,"
                 " resume_backup_remote: 'git@h:u/r.git'}\n")
    c = load_config(p)
    assert c.runs.resume_dir == "/r" and c.runs.backup_remote == "git@h:u/r.git"
    p.write_text(head + "\njobarr: {runs_db: x, runs_dir: y}\n")
    c = load_config(p)
    assert c.runs.resume_dir == "" and c.runs.backup_remote == ""


def test_first_version_and_live(conn):
    assert rs.live(conn) is None and rs.live_id(conn) is None
    vid = rs.add_version(conn, V1, source="import", note="Imported", expected_live=None)
    v = rs.live(conn)
    assert v["id"] == vid and v["parent_id"] is None and v["source"] == "import"
    assert v["sha256"] == rt.sha(V1) and v["note"] == "Imported"
    assert rs.can_undo(v) is False


def test_add_version_normalises(conn):
    vid = rs.add_version(conn, V1.replace("\n", "\r\n"), source="dev", note="", expected_live=None)
    assert rs.get_version(conn, vid)["content"] == V1


def test_add_version_stale_conflicts(conn):
    rs.add_version(conn, V1, source="import", note="", expected_live=None)
    with pytest.raises(rs.Conflict):
        rs.add_version(conn, V2, source="dev", note="", expected_live=None)


def test_create_draft_one_open(conn):
    v = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    d1 = rs.create_draft(conn, mode="hand", request="", base_version_id=v, content=V2,
                         fact_ids=None, layout_unlocked=False, replace=False)
    assert rs.get_draft(conn, d1)["status"] == "checking"
    assert rs.get_draft(conn, d1)["sha256"] == rt.sha(V2)
    with pytest.raises(rs.Conflict):
        rs.create_draft(conn, mode="claude", request="x", base_version_id=v, content=None,
                        fact_ids=[3], layout_unlocked=False, replace=False)
    d2 = rs.create_draft(conn, mode="claude", request="x", base_version_id=v, content=None,
                         fact_ids=[3], layout_unlocked=True, replace=True)
    assert rs.get_draft(conn, d1)["status"] == "discarded"
    d = rs.get_draft(conn, d2)
    assert d["status"] == "drafting" and json.loads(d["fact_ids_json"]) == [3]
    assert d["layout_unlocked"] == 1
    assert rs.open_draft(conn)["id"] == d2


def test_set_draft_guard(conn):
    v = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    did = rs.create_draft(conn, mode="claude", request="x", base_version_id=v, content=None,
                          fact_ids=None, layout_unlocked=False, replace=False)
    assert rs.discard(conn, did) is True
    assert rs.set_draft(conn, did, expect_status="drafting", status="checking", content=V2) is False
    assert rs.get_draft(conn, did)["status"] == "discarded"
    assert rs.get_draft(conn, did)["content"] is None
    assert rs.discard(conn, did) is False


def test_approve_happy(conn, root):
    v = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    did = ready_draft(conn, v)
    art = rs.artifact_dir(root, "drafts", did)
    art.mkdir(parents=True)
    (art / "resume.pdf").write_bytes(b"%PDF")
    new = rs.approve(conn, did, root=root)
    live = rs.live(conn)
    assert live["id"] == new and live["content"] == V2 and live["parent_id"] == v
    assert live["source"] == "claude" and live["note"] == "Make it two"
    assert rs.get_draft(conn, did)["status"] == "approved"
    assert (rs.artifact_dir(root, "versions", new) / "resume.pdf").read_bytes() == b"%PDF"


def test_approve_note_and_source(conn, root):
    v = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    did = rs.create_draft(conn, mode="hand", request="", base_version_id=v, content=V2,
                          fact_ids=None, layout_unlocked=False, replace=False)
    rs.set_draft(conn, did, expect_status="checking", status="ready",
                 check_json=json.dumps({"ok": True}), checked_sha=rt.sha(V2))
    new = rs.approve(conn, did, root=root)
    assert rs.get_version(conn, new)["source"] == "editor"
    assert rs.get_version(conn, new)["note"] == "Edited by hand"
    did = rs.create_draft(conn, mode="claude", request="x", base_version_id=new, content=None,
                          fact_ids=None, layout_unlocked=True, replace=False)
    rs.set_draft(conn, did, expect_status="drafting", status="checking", content=V3,
                 summary_json=json.dumps({"title": "Add three"}))
    rs.set_draft(conn, did, expect_status="checking", status="ready",
                 check_json=json.dumps({"ok": True}), checked_sha=rt.sha(V3))
    v3 = rs.approve(conn, did, root=root)
    assert rs.get_version(conn, v3)["source"] == "layout"
    assert rs.get_version(conn, v3)["note"] == "Add three"


@pytest.mark.parametrize("case", ["not_ready", "sha", "not_ok", "stale"])
def test_approve_refuses(conn, root, case):
    v = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    did = ready_draft(conn, v, ok=(case != "not_ok"))
    if case == "not_ready":
        rs.set_draft(conn, did, expect_status="ready", status="failed")
    elif case == "sha":
        conn.execute("UPDATE resume_drafts SET checked_sha='x' WHERE id=?", (did,))
    elif case == "stale":
        rs.add_version(conn, V3, source="dev", note="", expected_live=v)
    with pytest.raises(rs.Conflict) as e:
        rs.approve(conn, did, root=root)
    if case == "stale":
        assert str(e.value) == rs.STALE
    assert rs.get_draft(conn, did)["status"] != "approved"


def test_approve_twice_second_conflicts(conn, root):
    v = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    did = ready_draft(conn, v)
    rs.approve(conn, did, root=root)
    with pytest.raises(rs.Conflict):
        rs.approve(conn, did, root=root)
    assert conn.execute("SELECT COUNT(*) FROM resume_versions").fetchone()[0] == 2


def test_undo_chain(conn, root):
    v1 = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    v2 = rs.add_version(conn, V2, source="dev", note="", expected_live=v1)
    v3 = rs.add_version(conn, V3, source="dev", note="", expected_live=v2)
    art = rs.artifact_dir(root, "versions", v2)
    art.mkdir(parents=True)
    (art / "page-1.png").write_bytes(b"png2")
    v4 = rs.undo(conn, v3, root=root)
    d4 = rs.get_version(conn, v4)
    assert d4["content"] == V2 and d4["parent_id"] == v1 and d4["source"] == "undo"
    assert d4["note"] == f"Undo to v{v2}"
    assert (rs.artifact_dir(root, "versions", v4) / "page-1.png").read_bytes() == b"png2"
    with pytest.raises(rs.Conflict):
        rs.undo(conn, v3, root=root)  # stale tap
    v5 = rs.undo(conn, v4, root=root)
    d5 = rs.get_version(conn, v5)
    assert d5["content"] == V1 and d5["parent_id"] is None
    with pytest.raises(rs.Conflict) as e:
        rs.undo(conn, v5, root=root)
    assert str(e.value) == "Nothing to undo."
    assert conn.execute("SELECT COUNT(*) FROM resume_versions").fetchone()[0] == 5


def test_recover_clears_retry_after(conn):
    v = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    did = rs.create_draft(conn, mode="claude", request="x", base_version_id=v, content=None,
                          fact_ids=None, layout_unlocked=False, replace=False)
    rs.set_draft(conn, did, expect_status="drafting", retry_after="2099-01-01T00:00:00+00:00")
    assert rs.recover(conn) == 1
    assert rs.get_draft(conn, did)["retry_after"] is None


def test_settings_get_set_delete(conn):
    assert settings.get_value(conn, "k") is None
    settings.set_value(conn, "k", "1")
    settings.set_value(conn, "k", "2")
    assert settings.get_value(conn, "k") == "2"
    settings.set_value(conn, "k", None)
    assert settings.get_value(conn, "k") is None


def test_runs_has_master_version_id(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    assert "master_version_id" in cols


def test_cannot_undo_past_the_blocks_version(conn):
    v1 = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    v2 = rs.add_version(conn, V2, source="blocks", note="", expected_live=v1)
    assert rs.can_undo(rs.get_version(conn, v1)) is False
    assert rs.can_undo(rs.get_version(conn, v2)) is False
    v3 = rs.add_version(conn, V1, source="dev", note="", expected_live=v2)
    assert rs.can_undo(rs.get_version(conn, v3)) is True


def _blocked(text):
    return "\n".join([rt.HEADER_BEGIN, rt.HEADER_END, rt.FOOTER_BEGIN, rt.FOOTER_END]) + "\n" + text


def test_undo_stops_at_the_blocks_version(conn, root):
    v1 = rs.add_version(conn, V1, source="import", note="", expected_live=None)
    v2 = rs.add_version(conn, _blocked(V1), source="blocks", note="", expected_live=v1)
    # a direct Undo on the blocks version itself is refused
    with pytest.raises(rs.Conflict, match="Undo stops at the one-time resume update"):
        rs.undo(conn, v2, root=root)
    v3 = rs.add_version(conn, _blocked(V2), source="dev", note="", expected_live=v2)
    v4 = rs.undo(conn, v3, root=root)
    assert rs.get_version(conn, v4)["content"] == rs.get_version(conn, v2)["content"]
    assert rs.can_undo(rs.get_version(conn, v4), conn) is False
    with pytest.raises(rs.Conflict, match="Undo stops at the one-time resume update"):
        rs.undo(conn, v4, root=root)
    assert rs.live_id(conn) == v4
    # an ordinary edit on top still has Undo
    assert rs.can_undo(rs.get_version(conn, v3), conn) is True


TEMPLATE = (Path(__file__).parent.parent / "workflow" / "resume" / "template.tex").read_text(
    encoding="utf-8")


def test_seed_template_on_an_empty_db(conn):
    vid = rs.seed_template(conn, TEMPLATE)
    v = rs.live(conn)
    assert v["id"] == vid and v["source"] == "template" and rs.is_template(v)
    assert rs.seed_template(conn, TEMPLATE) is None


def test_seed_template_does_nothing_when_a_version_exists(conn):
    rs.add_version(conn, V1, source="import", note="", expected_live=None)
    assert rs.seed_template(conn, TEMPLATE) is None
    assert not rs.is_template(rs.live(conn))


def test_is_template_with_no_version():
    assert rs.is_template(None)


def test_undo_back_to_the_template_is_the_template(conn, root):
    t = rs.seed_template(conn, TEMPLATE)
    v = rs.add_version(conn, TEMPLATE.replace("Your Name", "Jordan Avery"), source="import",
                       note="Imported", expected_live=t)
    assert rs.can_undo(rs.get_version(conn, v), conn)
    rs.undo(conn, v, root=root)
    assert rs.is_template(rs.live(conn)) and rs.live(conn)["source"] == "template"
