"""/api/resume: live resume, drafts, approve, undo, unlock, files."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jobarr import auth, memory, resume_store as rs, resume_tex as rt, runs

MASTER = (Path(__file__).parent / "fixtures" / "master.tex").read_text(encoding="utf-8")
BODY = rt.split(MASTER)[1]
BUZZ_LAST = "\\item Entered crew notes into the county road condition log"
NEW = "\\item Set out traffic control for two culvert replacements on county roads."


def with_bullet(text: str) -> str:
    i = text.index(BUZZ_LAST)
    j = text.index("\n", i) + 1
    return text[:j] + NEW + "\n" + text[j:]


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def conn(cfg):
    c = runs.connect(cfg.runs.runs_db)
    yield c
    c.close()


@pytest.fixture
def live(cfg, conn):
    vid = rs.add_version(conn, MASTER, source="import", note="Imported", expected_live=None)
    d = rs.artifact_dir(rs.resume_dir(cfg), "versions", vid)
    d.mkdir(parents=True)
    for name in ("resume.pdf", "page-1.png", "page-2.png", "page-10.png"):
        (d / name).write_bytes(b"x")
    return vid


def make_ready(conn, cfg, did):
    d = rs.get_draft(conn, did)
    rs.set_draft(conn, did, expect_status="checking", status="ready",
                 check_json=json.dumps({"ok": True, "problems": [], "changed_pages": [2]}),
                 checked_sha=d["sha256"])
    art = rs.artifact_dir(rs.resume_dir(cfg), "drafts", did)
    art.mkdir(parents=True, exist_ok=True)
    (art / "page-1.png").write_bytes(b"p1")
    (art / "page-2.png").write_bytes(b"p2")
    (art / "resume.pdf").write_bytes(b"%PDF")


def hand(client, text, **kw):
    """A by-hand draft based on the version /source hands out, in the lock mode it reports."""
    src = client.get("/api/resume/source").get_json()
    body = {"mode": "hand", "text": text, "base_version_id": src.get("version_id"),
            "unlocked": bool(src.get("unlocked")), **kw}
    return client.post("/api/resume/drafts", json=body)


def test_get_resume_empty(client):
    body = client.get("/api/resume").get_json()
    assert body["ok"] and body["live"] is None and body["open_draft"] is None
    assert body["can_undo"] is False and body["unlock_until"] is None


def test_get_resume_live(client, live):
    body = client.get("/api/resume").get_json()
    lv = body["live"]
    assert lv["id"] == live and lv["source"] == "import" and lv["note"] == "Imported"
    assert lv["pages"] == 3
    assert lv["page_urls"] == [f"/api/resume/files/versions/{live}/page-{n}.png" for n in (1, 2, 10)]
    assert lv["pdf_url"] == f"/api/resume/files/versions/{live}/resume.pdf"
    assert body["can_undo"] is False
    assert body["backup"] == {"pending": True, "error": None}


def test_source_locked_is_body(client, live):
    body = client.get("/api/resume/source").get_json()
    assert body["text"] == BODY and body["unlocked"] is False


def test_create_hand_draft_splices_live_header(client, conn, live):
    text = rt.split(with_bullet(MASTER))[1].replace("\n", "\r\n")
    r = hand(client, text)
    assert r.status_code == 201, r.get_json()
    d = rs.get_draft(conn, r.get_json()["draft"]["id"])
    assert d["status"] == "checking" and d["mode"] == "hand"
    assert d["content"] == with_bullet(MASTER)
    assert d["layout_unlocked"] == 0


def test_create_hand_draft_with_preamble_locked(client, conn, live):
    r = hand(client, MASTER)
    assert r.status_code == 201
    assert rs.get_draft(conn, r.get_json()["draft"]["id"])["status"] == "checking"


def test_one_open_draft_409_then_replace(client, conn, live):
    first = hand(client, BODY + "\n").get_json()["draft"]["id"]
    r = client.post("/api/resume/drafts", json={"mode": "claude", "request": "Add X"})
    assert r.status_code == 409 and r.get_json()["open_draft_id"] == first
    r = client.post("/api/resume/drafts", json={"mode": "claude", "request": "Add X", "replace": True})
    assert r.status_code == 201
    assert rs.get_draft(conn, first)["status"] == "discarded"
    assert rs.get_draft(conn, r.get_json()["draft"]["id"])["status"] == "drafting"


@pytest.mark.parametrize("payload", [
    {"mode": "claude", "request": "  "},
    {"mode": "claude", "request": "x" * 20_001},
    {"mode": "claude", "request": "x", "fact_ids": "1"},
    {"mode": "claude", "request": "x", "fact_ids": [1, "2"]},
    {"mode": "claude", "request": "x", "fact_ids": [True]},
    {"mode": "hand", "text": ""},
    {"mode": "hand", "text": "a" * 1_000_001},
    {"mode": "zzz", "request": "x"},
])
def test_create_draft_validation(client, live, payload):
    r = client.post("/api/resume/drafts", json=payload)
    assert r.status_code == 400 and r.get_json()["ok"] is False


def test_create_draft_without_live_409(client):
    r = client.post("/api/resume/drafts", json={"mode": "claude", "request": "Add X"})
    assert r.status_code == 409
    assert r.get_json()["error"] == "No master resume yet. Load one on the server first."


def test_get_draft_changes_and_stale(client, conn, cfg, live):
    fid = memory.add_fact(conn, "cloud", "Ran a status page.", "manual")
    did = client.post("/api/resume/drafts", json={"mode": "claude", "request": "Add it",
                                                  "fact_ids": [fid]}).get_json()["draft"]["id"]
    rs.set_draft(conn, did, expect_status="drafting", status="checking",
                 content=with_bullet(MASTER),
                 summary_json=json.dumps({"title": "Add status page",
                                          "skipped": [{"fact_id": fid, "reason": "Covered"}]}))
    make_ready(conn, cfg, did)
    d = client.get(f"/api/resume/drafts/{did}").get_json()["draft"]
    assert d["status"] == "ready" and d["stale"] is False and d["fact_ids"] == [fid]
    assert d["base_version_id"] == live
    assert d["title"] == "Add status page"
    assert d["skipped"] == [{"fact_id": fid, "fact": "Ran a status page.", "reason": "Covered"}]
    assert d["changes"][0]["added"] == [NEW[len("\\item "):]]
    assert "+" + NEW in d["latex_diff"]
    assert d["checks"]["changed_pages"] == [2]
    assert d["page_urls"] == [f"/api/resume/files/drafts/{did}/page-{n}.png" for n in (1, 2)]
    assert d["pdf_url"] == f"/api/resume/files/drafts/{did}/resume.pdf"
    assert d["text"] == rt.split(with_bullet(MASTER))[1]
    rs.add_version(conn, MASTER.replace("Morgan", "M."), source="dev", note="", expected_live=live)
    assert client.get(f"/api/resume/drafts/{did}").get_json()["draft"]["stale"] is True


def test_get_draft_404(client):
    assert client.get("/api/resume/drafts/999").status_code == 404


def test_api_approve_double_tap(client, conn, cfg, live):
    did = hand(client, rt.split(with_bullet(MASTER))[1]).get_json()["draft"]["id"]
    make_ready(conn, cfg, did)
    r1 = client.post(f"/api/resume/drafts/{did}/approve")
    r2 = client.post(f"/api/resume/drafts/{did}/approve")
    assert r1.status_code == 200 and r2.status_code == 409
    assert conn.execute("SELECT COUNT(*) FROM resume_versions").fetchone()[0] == 2
    body = client.get("/api/resume").get_json()
    assert body["live"]["id"] == r1.get_json()["version_id"] and body["can_undo"] is True
    assert body["live"]["page_urls"]  # draft artifacts were copied


def test_discard(client, conn, live):
    did = hand(client, BODY).get_json()["draft"]["id"]
    assert client.post(f"/api/resume/drafts/{did}/discard").status_code == 200
    r = client.post(f"/api/resume/drafts/{did}/discard")
    assert r.status_code == 409 and r.get_json()["error"] == "Draft isn't open."


def test_undo_endpoint(client, conn, live):
    v2 = rs.add_version(conn, with_bullet(MASTER), source="dev", note="", expected_live=live)
    r = client.post("/api/resume/undo", json={"expected_live_id": v2})
    assert r.status_code == 200
    assert rs.live(conn)["content"] == MASTER
    r = client.post("/api/resume/undo", json={"expected_live_id": v2})
    assert r.status_code == 409
    assert client.post("/api/resume/undo", json={}).status_code == 400


def test_undo_stops_at_the_blocks_version_in_the_api(client, conn, live):
    from jobarr import resume_tex as rt
    unmarked = "\\begin{document}\nx\n\\end{document}\n"
    marked = "\n".join([rt.HEADER_BEGIN, rt.HEADER_END, rt.FOOTER_BEGIN, rt.FOOTER_END]) + "\n" + unmarked
    v1 = rs.add_version(conn, unmarked, source="dev", note="", expected_live=live)
    v2 = rs.add_version(conn, marked, source="blocks", note="", expected_live=v1)
    v3 = rs.add_version(conn, marked + "% e\n", source="dev", note="", expected_live=v2)
    v4 = client.post("/api/resume/undo", json={"expected_live_id": v3}).get_json()["version_id"]
    body = client.get("/api/resume").get_json()
    assert body["live"]["id"] == v4 and body["can_undo"] is False
    r = client.post("/api/resume/undo", json={"expected_live_id": v4})
    assert r.status_code == 409 and r.get_json()["error"] == "Undo stops at the one-time resume update."


@pytest.mark.parametrize("path", [
    "/api/resume/files/versions/1/..%2F..%2Fjobhub.db",
    "/api/resume/files/versions/1/resume.tex",
    "/api/resume/files/other/1/resume.pdf",
    "/api/resume/files/versions/1/page-1.png.bak",
    "/api/resume/files/versions/77/resume.pdf",
])
def test_files_name_whitelist(client, live, path):
    assert client.get(path).status_code == 404


def test_files_serves_page(client, live):
    r = client.get(f"/api/resume/files/versions/{live}/page-2.png")
    assert r.status_code == 200 and r.data == b"x"


def test_unlock_flow(logged_in, conn, live, monkeypatch):
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    r = logged_in.post("/api/resume/unlock", json={"password": "nope"})
    assert r.status_code == 403 and r.get_json()["error"] == "Wrong password."
    r = logged_in.post("/api/resume/unlock", json={"password": "pw"})
    assert r.status_code == 200
    until = datetime.fromisoformat(r.get_json()["unlock_until"])
    left = until - datetime.now(timezone.utc)
    assert timedelta(minutes=14) < left <= timedelta(minutes=15)
    assert logged_in.get("/api/resume").get_json()["unlock_until"]
    src = logged_in.get("/api/resume/source").get_json()
    assert src["unlocked"] is True and src["text"] == MASTER
    did = hand(logged_in, MASTER.replace("Morgan Reyes", "M. Reyes")).get_json()["draft"]["id"]
    d = rs.get_draft(conn, did)
    assert d["layout_unlocked"] == 1 and "M. Reyes" in d["content"]
    assert logged_in.post("/api/resume/lock").status_code == 200
    assert logged_in.get("/api/resume/source").get_json()["unlocked"] is False


def test_unlock_expires(logged_in, live, monkeypatch):
    logged_in.post("/api/resume/unlock", json={"password": "pw"})
    with logged_in.session_transaction() as s:
        s["unlock_until"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    assert logged_in.get("/api/resume/source").get_json()["unlocked"] is False


def test_unlock_dev_mode_any_password(client, live):
    assert client.post("/api/resume/unlock", json={"password": ""}).status_code == 200
    assert client.get("/api/resume/source").get_json()["unlocked"] is True


# ---- review fixes: by-hand text is tied to the version and lock mode it was loaded in

def test_source_returns_version_id(client, live):
    assert client.get("/api/resume/source").get_json()["version_id"] == live


def test_hand_draft_requires_base_version(client, live):
    r = client.post("/api/resume/drafts", json={"mode": "hand", "text": BODY})
    assert r.status_code == 400


def test_hand_draft_stale_base_409(client, conn, live):
    v2 = rs.add_version(conn, with_bullet(MASTER), source="dev", note="", expected_live=live)
    r = client.post("/api/resume/drafts", json={"mode": "hand", "text": BODY,
                                                "base_version_id": live, "unlocked": False})
    assert r.status_code == 409
    assert r.get_json()["error"] == ("The resume changed since you opened it. Your text is kept; "
                                     "copy it, then reload to start from the new version.")
    assert rs.open_draft(conn) is None
    assert v2 == rs.live_id(conn)


def test_hand_draft_unlock_expired_409(client, conn, live):
    r = client.post("/api/resume/drafts", json={"mode": "hand", "text": MASTER,
                                                "base_version_id": live, "unlocked": True})
    assert r.status_code == 409
    assert r.get_json()["error"] == "Unlock layout expired. Unlock again; your text is kept."


def test_hand_draft_locked_text_while_unlocked_is_spliced(client, conn, live):
    client.post("/api/resume/unlock", json={"password": ""})
    r = client.post("/api/resume/drafts", json={"mode": "hand", "text": rt.split(with_bullet(MASTER))[1],
                                                "base_version_id": live, "unlocked": False})
    assert r.status_code == 201
    d = rs.get_draft(conn, r.get_json()["draft"]["id"])
    assert d["layout_unlocked"] == 0 and d["content"] == with_bullet(MASTER)


def test_get_resume_needs_blocks(client, conn, live):
    from tests.resume_fakes import sample_marked, sample_unmarked
    # the shared fixture is already marked; an unmarked live resume asks for the blocks
    assert client.get("/api/resume").get_json()["needs_blocks"] is False
    old = rs.add_version(conn, sample_unmarked(), source="import", note="", expected_live=live)
    assert client.get("/api/resume").get_json()["needs_blocks"] is True
    v = rs.add_version(conn, sample_marked(), source="blocks", note="", expected_live=old)
    body = client.get("/api/resume").get_json()
    assert body["needs_blocks"] is False and body["can_undo"] is False
    assert rs.live_id(conn) == v


# ---- import drafts: review and Approve save the details and the resume together ----

JORDAN = {"full_name": "Jordan Avery", "email": "jordan.avery@example.com", "phone": "555-010-0100",
          "links": ["https://example.com/jordan"], "signoff": ""}


def make_import(conn, cfg, details=JORDAN, status="ready"):
    from jobarr import profile as prof
    base = rs.seed_template(conn, MASTER)
    did = rs.create_draft(conn, mode="import", request="", base_version_id=base,
                          content=with_bullet(MASTER), fact_ids=None, layout_unlocked=False,
                          replace=False, hold=True)
    rs.set_draft(conn, did, expect_status="ready", status="checking")
    make_ready(conn, cfg, did)
    if details is not None:
        rs.set_details(conn, did, details)
    if status != "ready":
        rs.set_draft(conn, did, expect_status="ready", status=status)
    assert prof.get(conn) is None
    return did


def profile_now(conn):
    from jobarr import profile as prof
    return prof.get(conn)


def live_now(conn):
    return rs.live(conn)


def approve_import(client, did, **body):
    return client.post(f"/api/resume/drafts/{did}/approve", json=body)


def test_draft_view_carries_details_and_mode(client, conn, cfg):
    did = make_import(conn, cfg)
    d = client.get(f"/api/resume/drafts/{did}").get_json()["draft"]
    assert d["mode"] == "import" and d["details"]["full_name"] == "Jordan Avery"


def test_draft_view_import_skipped_items_carry_their_quoted_text(client, conn, cfg):
    did = make_import(conn, cfg)
    rs.set_draft(conn, did, expect_status="ready", summary_json=json.dumps(
        {"title": "t", "skipped": [{"text": "Hobbies: hiking", "reason": "No place for it."}]}))
    d = client.get(f"/api/resume/drafts/{did}").get_json()["draft"]
    assert d["skipped"][0]["text"] == "Hobbies: hiking"
    assert d["skipped"][0]["reason"] == "No place for it."


def test_draft_view_details_null_for_other_modes(client, conn, live):
    did = hand(client, rt.split(with_bullet(MASTER))[1]).get_json()["draft"]["id"]
    d = client.get(f"/api/resume/drafts/{did}").get_json()["draft"]
    assert d["mode"] == "hand" and d["details"] is None


def test_put_details_rechecks_the_draft(client, conn, cfg):
    did = make_import(conn, cfg)
    r = client.put(f"/api/resume/drafts/{did}/details",
                   json={**JORDAN, "full_name": "Jordan Q Avery"})
    assert r.status_code == 200
    d = r.get_json()["draft"]
    assert d["status"] == "checking" and d["details"]["full_name"] == "Jordan Q Avery"
    assert d["details"]["short_name"] == "Jordan"
    assert json.loads(rs.get_draft(conn, did)["details_json"])["full_name"] == "Jordan Q Avery"


def test_put_details_from_failed_status(client, conn, cfg):
    did = make_import(conn, cfg, status="failed")
    r = client.put(f"/api/resume/drafts/{did}/details", json=JORDAN)
    assert r.status_code == 200 and r.get_json()["draft"]["status"] == "checking"


def test_put_details_rejects_a_bad_field(client, conn, cfg):
    did = make_import(conn, cfg)
    r = client.put(f"/api/resume/drafts/{did}/details", json={**JORDAN, "email": "nope"})
    assert r.status_code == 400 and r.get_json()["field"] == "email"
    d = rs.get_draft(conn, did)
    assert json.loads(d["details_json"])["email"] == JORDAN["email"] and d["status"] == "ready"


def test_put_details_allows_a_partial_set(client, conn, cfg):
    did = make_import(conn, cfg)
    r = client.put(f"/api/resume/drafts/{did}/details", json={"full_name": "Jordan Avery"})
    assert r.status_code == 200 and r.get_json()["draft"]["details"]["email"] == ""


def test_put_details_only_for_import_ready_or_failed(client, conn, cfg, live):
    did = hand(client, rt.split(with_bullet(MASTER))[1]).get_json()["draft"]["id"]
    assert client.put(f"/api/resume/drafts/{did}/details", json=JORDAN).status_code == 409
    conn.execute("UPDATE resume_drafts SET status='discarded'")
    base = rs.live_id(conn)
    did2 = rs.create_draft(conn, mode="import", request="", base_version_id=base, content=None,
                           fact_ids=None, layout_unlocked=False, replace=False)  # drafting
    assert client.put(f"/api/resume/drafts/{did2}/details", json=JORDAN).status_code == 409
    assert client.put("/api/resume/drafts/999/details", json=JORDAN).status_code == 404


def test_approve_import_saves_profile_and_version(client, conn, cfg):
    did = make_import(conn, cfg)
    r = approve_import(client, did, details=JORDAN)
    assert r.status_code == 200
    assert profile_now(conn)["full_name"] == "Jordan Avery"
    assert profile_now(conn)["short_name"] == "Jordan"
    assert live_now(conn)["source"] == "import" and live_now(conn)["id"] == r.get_json()["version_id"]


def test_approve_import_uses_stored_details_when_none_sent(client, conn, cfg):
    did = make_import(conn, cfg)
    assert approve_import(client, did).status_code == 200
    assert profile_now(conn)["email"] == JORDAN["email"]


def test_approve_import_unchanged_details_do_not_mark_refresh(client, conn, cfg):
    from jobarr import profile as prof, settings
    did = make_import(conn, cfg)
    assert approve_import(client, did, details=JORDAN).status_code == 200
    assert settings.get_value(conn, prof.REFRESH_KEY) != "1"


def test_approve_import_with_a_changed_name_marks_refresh(client, conn, cfg):
    from jobarr import profile as prof, settings
    did = make_import(conn, cfg)
    assert approve_import(client, did, details={**JORDAN, "full_name": "Jordan Q Avery"}).status_code == 200
    assert settings.get_value(conn, prof.REFRESH_KEY) == "1"


def test_approve_import_without_an_email_is_refused(client, conn, cfg):
    did = make_import(conn, cfg, details=None)
    r = approve_import(client, did, details={"full_name": "Jordan Avery"})
    assert r.status_code == 400 and r.get_json()["error"] == "Check your details above the resume."
    assert r.get_json()["field"] == "email"
    assert profile_now(conn) is None and live_now(conn)["source"] == "template"
    assert rs.get_draft(conn, did)["status"] == "ready"


def test_approve_import_with_no_details_at_all_is_refused(client, conn, cfg):
    did = make_import(conn, cfg, details=None)
    r = approve_import(client, did)
    assert r.status_code == 400 and profile_now(conn) is None


def test_approve_failure_keeps_neither(client, conn, cfg, monkeypatch):
    did = make_import(conn, cfg)

    def boom(*a, **k):
        raise rs.Conflict("This draft hasn't passed its checks.")
    monkeypatch.setattr(rs, "_approve_in_tx", boom)
    r = approve_import(client, did, details=JORDAN)
    assert r.status_code == 409
    assert profile_now(conn) is None and live_now(conn)["source"] == "template"
    assert rs.get_draft(conn, did)["status"] == "ready"


def test_approve_import_stale_keeps_no_profile(client, conn, cfg):
    did = make_import(conn, cfg)
    rs.add_version(conn, MASTER, source="editor", note="x", expected_live=rs.live_id(conn))
    r = approve_import(client, did, details=JORDAN)
    assert r.status_code == 409 and profile_now(conn) is None


def test_approve_of_a_hand_draft_ignores_details(client, conn, cfg, live):
    did = hand(client, rt.split(with_bullet(MASTER))[1]).get_json()["draft"]["id"]
    make_ready(conn, cfg, did)
    r = approve_import(client, did, details={"full_name": "x"})
    assert r.status_code == 200 and profile_now(conn) is None
    assert live_now(conn)["source"] == "editor"


def test_put_details_refuses_a_draft_with_no_content(client, conn, cfg):
    did = make_import(conn, cfg)
    conn.execute("UPDATE resume_drafts SET content=NULL WHERE id=?", (did,))
    r = client.put(f"/api/resume/drafts/{did}/details", json=JORDAN)
    assert r.status_code == 409


SAVED = {"full_name": "Jordan Avery", "short_name": "Jordan", "email": "jordan.avery@example.com",
         "phone": "555-010-0100", "signoff": "Best, Jordan", "links": ["https://example.com/jordan"]}


def test_approve_import_keeps_the_saved_signoff_and_short_name(client, conn, cfg):
    from jobarr import profile as prof
    did = make_import(conn, cfg)
    prof.save(conn, {**SAVED, "short_name": "Jo"})
    r = approve_import(client, did, details={**JORDAN, "signoff": "", "short_name": ""})
    assert r.status_code == 200
    p = profile_now(conn)
    assert p["signoff"] == "Best, Jordan" and p["short_name"] == "Jo"


def test_approve_import_changed_name_does_not_borrow_the_saved_short_name(client, conn, cfg):
    from jobarr import profile as prof
    did = make_import(conn, cfg)
    prof.save(conn, {**SAVED, "short_name": "Jo"})
    assert approve_import(client, did, details={**JORDAN, "full_name": "Casey Rowe"}).status_code == 200
    assert profile_now(conn)["short_name"] == "Casey"


def test_approve_import_marks_refresh_when_the_saved_profile_differs(client, conn, cfg):
    from jobarr import profile as prof, settings
    did = make_import(conn, cfg)
    prof.save(conn, {**SAVED, "full_name": "Jordan Q Avery"})
    assert settings.get_value(conn, prof.REFRESH_KEY) != "1"
    assert approve_import(client, did, details=JORDAN).status_code == 200
    assert settings.get_value(conn, prof.REFRESH_KEY) == "1"


def test_a_fresh_install_offers_the_import(app, cfg):
    """Empty database, as the page sees it: no version, flagged as the template, import works."""
    repo = Path(cfg.repo_path) / "resume"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "template.tex").write_text(
        (Path(__file__).resolve().parents[1] / "workflow" / "resume" / "template.tex")
        .read_text(encoding="utf-8"), encoding="utf-8")
    client = app.test_client()
    body = client.get("/api/resume").get_json()
    assert body["live"] is None and body["is_template"] is True
    r = client.post("/api/resume/import", json={"text": "Jordan Avery\n" + "Built a status page.\n" * 20})
    assert r.status_code == 200
    body = client.get("/api/resume").get_json()
    assert body["is_template"] is True and body["open_draft"]["id"] == r.get_json()["draft_id"]


def test_is_template_is_false_for_a_real_resume(client, live):
    assert client.get("/api/resume").get_json()["is_template"] is False
