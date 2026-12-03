"""One-time CSV import into the applications table, plus backfill."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jobarr import applications as apps
from jobarr import db, runs, tracker_import
from jobarr import autopilot

from tests.conftest import insert_job

FIXTURE = Path(__file__).parent / "fixtures" / "tracker_import.csv"


@pytest.fixture
def csv_path(tmp_path):
    p = tmp_path / "applications.csv"
    shutil.copyfile(FIXTURE, p)
    return str(p)


@pytest.fixture
def seeded(cfg):
    insert_job(cfg)  # greenhouse/acme/1, url http://x/1
    insert_job(cfg, ats="demo", company="example", company_name="Initech", job_id="P-1001",
               title="Data Co-op", url="https://demo.example/P-1001")
    insert_job(cfg, ats="lever", company="hooli", company_name="Hooli", job_id="abc",
               title="Platform Intern", url="https://jobs.lever.co/hooli/abc")
    return cfg


def _rows(cfg):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return apps.list_apps(conn)
    finally:
        conn.close()


def _by(rows, company):
    return [r for r in rows if r["company"] == company]


def test_import_counts_and_mapping(seeded, csv_path):
    s = tracker_import.run_import(seeded, csv_path)
    assert s["read"] == 8 and s["imported"] == 8 and s["skipped"] == 0
    rows = _rows(seeded)
    acme = _by(rows, "Acme")[0]
    assert acme["status"] == "applied"
    assert acme["notes"] == 'fit 7/10, "good" match\nsecond line'
    assert acme["applied_at"].startswith("2026-09-1")  # local noon -> UTC, same or next day
    globex = _by(rows, "Globex")[0]
    assert globex["status"] == "" and globex["applied_at"] is None
    prepared = [r for r in _by(rows, "Initech") if r["status"] == "prepared"][0]
    assert prepared["applied_at"] is None
    wonka = _by(rows, "Wonka")[0]
    assert wonka["status"] == "" and wonka["notes"].startswith("[status: maybe] ")


def test_import_resolves_keys(seeded, csv_path):
    s = tracker_import.run_import(seeded, csv_path)
    rows = _rows(seeded)
    assert _by(rows, "Acme")[0]["posting_key"] == "greenhouse/acme/1"
    assert _by(rows, "Hooli")[0]["posting_key"] == "lever/hooli/abc"
    assert _by(rows, "Wonka")[0]["posting_key"] == "https://jobs.ashbyhq.com/wonka/1"
    assert _by(rows, "Umbrella")[0]["posting_key"] is None
    assert _by(rows, "Globex")[0]["posting_key"] is None
    assert s["unresolved"] == 3  # Umbrella, Vandelay, Globex


def test_collision_keeps_furthest_status(seeded, csv_path):
    s = tracker_import.run_import(seeded, csv_path)
    initech = {r["status"]: r for r in _by(_rows(seeded), "Initech")}
    assert initech["interview"]["posting_key"] == "demo/example/P-1001"
    assert initech["prepared"]["posting_key"] is None
    assert len(s["collisions"]) == 1
    c = s["collisions"][0]
    assert c["posting_key"] == "demo/example/P-1001"
    assert c["kept_row"] == initech["interview"]["id"]
    assert c["other_rows"] == [initech["prepared"]["id"]]


def test_import_is_idempotent(seeded, csv_path):
    tracker_import.run_import(seeded, csv_path)
    s = tracker_import.run_import(seeded, csv_path)
    assert s["imported"] == 0 and s["skipped"] == s["read"] == 8
    assert len(_rows(seeded)) == 8


def test_import_rerun_after_app_writes(seeded, csv_path):
    tracker_import.run_import(seeded, csv_path)
    conn = runs.connect(seeded.runs.runs_db)
    try:
        apps.record_applied(conn, posting_key="greenhouse/new/9", company="New", role="R",
                            source="greenhouse", posting_url=None, via="mark_applied")
    finally:
        conn.close()
    s = tracker_import.run_import(seeded, csv_path)
    assert s["imported"] == 0
    assert len(_rows(seeded)) == 9


def test_import_key_already_held_by_app_row(seeded, csv_path):
    conn = runs.connect(seeded.runs.runs_db)
    try:
        held = apps.record_prepared(conn, posting_key="greenhouse/acme/1", company="Acme",
                                    role="SWE Intern", source="greenhouse", posting_url=None,
                                    fit_notes="fit 8/10", run_id=5)
    finally:
        conn.close()
    s = tracker_import.run_import(seeded, csv_path)
    acme = _by(_rows(seeded), "Acme")
    imported = [r for r in acme if r["id"] != held][0]
    assert imported["posting_key"] is None
    assert any(c["posting_key"] == "greenhouse/acme/1" and c["kept_row"] == held
               for c in s["collisions"])


def _autoapply_applied(cfg, posting_id, updated_at, source="demo"):
    conn = runs.connect(cfg.runs.runs_db)
    try:
        autopilot.import_rows(conn, source, [{"job_id": posting_id, "requested_at": updated_at,
                                              "status": "applied", "updated_at": updated_at}])
    finally:
        conn.close()


def _user_applied(cfg, ats, company, job_id):
    conn = db.write_conn(cfg.db_path)
    conn.execute("UPDATE jobs SET user_status='applied' WHERE ats=? AND company=? AND job_id=?",
                 (ats, company, job_id))
    conn.commit()
    conn.close()


def _empty_csv(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("date,company,role,source,posting_id_or_url,status,notes\n")
    return str(p)


def test_backfill_from_autoapply_and_user_status(cfg, tmp_path):
    insert_job(cfg, ats="demo", company="example", company_name="Initech", job_id="555",
               title="Data Co-op", url="https://demo.example/555")
    insert_job(cfg, ats="lever", company="hooli", company_name="Hooli", job_id="abc",
               title="Platform Intern", url="https://jobs.lever.co/hooli/abc")
    _autoapply_applied(cfg, "555", "2026-10-20T18:00:00+00:00")
    _user_applied(cfg, "lever", "hooli", "abc")
    Path(cfg.log_path).write_text(
        "2026-10-02T17:00:00+00:00\tuser_status\tlever/hooli/abc -> 'applied'\n")
    s = tracker_import.run_import(cfg, _empty_csv(tmp_path))
    got = {b["company"]: b for b in s["backfilled"]}
    assert set(got) == {"Initech", "Hooli"}
    assert got["Initech"]["applied_at"] == "2026-10-20T18:00:00+00:00"
    assert got["Initech"]["date_source"] == "autoapply" and not got["Initech"]["estimated"]
    assert got["Hooli"]["applied_at"] == "2026-10-02T17:00:00+00:00"
    assert got["Hooli"]["date_source"] == "log" and not got["Hooli"]["estimated"]
    rows = _rows(cfg)
    assert {r["posting_key"] for r in rows} == {"demo/example/555", "lever/hooli/abc"}
    assert all(r["status"] == "applied" for r in rows)


def test_backfill_date_fallbacks_are_estimated(cfg, tmp_path):
    insert_job(cfg, ats="lever", company="hooli", company_name="Hooli", job_id="abc",
               title="Platform Intern", url="https://jobs.lever.co/hooli/abc")
    insert_job(cfg, ats="lever", company="hooli", company_name="Hooli", job_id="def",
               title="Data Intern", url="https://jobs.lever.co/hooli/def")
    _user_applied(cfg, "lever", "hooli", "abc")
    _user_applied(cfg, "lever", "hooli", "def")
    conn = runs.connect(cfg.runs.runs_db)
    try:
        conn.execute(
            "INSERT INTO runs (kind, inbox_relpath, out_folder, job_ats, job_company, job_id, status,"
            " created_at, finished_at) VALUES ('apply','x','y','lever','hooli','abc','done',"
            " '2026-10-05T00:00:00+00:00','2026-10-05T01:00:00+00:00')")
    finally:
        conn.close()
    s = tracker_import.run_import(cfg, _empty_csv(tmp_path))
    got = {b["role"]: b for b in s["backfilled"]}
    assert got["Platform Intern"]["date_source"] == "run"
    assert got["Platform Intern"]["applied_at"] == "2026-10-05T01:00:00+00:00"
    assert got["Platform Intern"]["estimated"] is True
    assert got["Data Intern"]["date_source"] == "first_seen"
    assert got["Data Intern"]["estimated"] is True


def test_backfill_advances_prepared_import(seeded, csv_path):
    # the CSV has Initech P-1001 twice; the keyed row is 'interview' -> already sent.
    # Mark a jobwatch job applied whose CSV row is 'prepared' instead.
    insert_job(seeded, ats="greenhouse", company="glob", company_name="Globex", job_id="7",
               title="QA Co-op", url="https://boards.greenhouse.io/glob/7")
    _user_applied(seeded, "greenhouse", "glob", "7")
    s = tracker_import.run_import(seeded, csv_path)
    globex = _by(_rows(seeded), "Globex")
    assert len(globex) == 1
    assert globex[0]["posting_key"] == "greenhouse/glob/7"  # strict company + title match
    assert globex[0]["status"] == "applied"
    assert s["advanced"] == 1
    assert all(b["company"] != "Globex" for b in s["backfilled"])


def test_backfill_skips_autoapply_without_job(cfg, tmp_path):
    _autoapply_applied(cfg, "404", "2026-10-20T18:00:00+00:00")
    s = tracker_import.run_import(cfg, _empty_csv(tmp_path))
    assert s["backfilled"] == []
    assert s["backfill_skipped"] == ["404"]


def test_backfill_is_idempotent(cfg, tmp_path):
    insert_job(cfg, ats="lever", company="hooli", company_name="Hooli", job_id="abc",
               title="Platform Intern", url="https://jobs.lever.co/hooli/abc")
    _user_applied(cfg, "lever", "hooli", "abc")
    tracker_import.run_import(cfg, _empty_csv(tmp_path))
    s = tracker_import.run_import(cfg, _empty_csv(tmp_path))
    assert s["backfilled"] == [] and s["advanced"] == 0
    assert len(_rows(cfg)) == 1


def test_cli_prints_summary(seeded, csv_path, monkeypatch, capsys):
    monkeypatch.setattr(tracker_import, "load_config", lambda path=None: seeded)
    assert tracker_import.main([csv_path]) == 0
    out = capsys.readouterr().out
    assert "read 8" in out and "imported 8" in out


def _one_row_csv(tmp_path, line):
    p = tmp_path / "one.csv"
    p.write_text("date,company,role,source,posting_id_or_url,status,notes\n" + line + "\n")
    return str(p)


def test_company_substring_does_not_link(cfg, tmp_path):
    insert_job(cfg, ats="simplify", company="meta", company_name="Meta", job_id="913",
               title="Software Engineer Intern", url="https://www.metacareers.com/jobs/1")
    csv_path = _one_row_csv(tmp_path, "2026-07-06,Nox Metals,Software Engineer Intern,jobwatch:ashby,"
                                      "https://jobs.ashbyhq.com/nox-metals/6edc,prepared,")
    tracker_import.run_import(cfg, csv_path)
    row = _rows(cfg)[0]
    assert row["posting_key"] == "https://jobs.ashbyhq.com/nox-metals/6edc"
    assert row["posting_url"] == "https://jobs.ashbyhq.com/nox-metals/6edc"


def test_blank_posting_links_on_exact_company_and_title(cfg, tmp_path):
    insert_job(cfg, ats="lever", company="acme", company_name="Acme", job_id="7",
               title="Data Co-op", url="https://jobs.lever.co/acme/7")
    insert_job(cfg, ats="lever", company="acmex", company_name="Acme Experiences", job_id="8",
               title="Data Co-op", url="https://jobs.lever.co/acmex/8")
    tracker_import.run_import(cfg, _one_row_csv(tmp_path, "2026-07-06,Acme,Data Co-op,x,,applied,"))
    assert _rows(cfg)[0]["posting_key"] == "lever/acme/7"


def test_csv_url_kept_even_when_linked(cfg, tmp_path):
    insert_job(cfg, ats="lever", company="acme", company_name="Acme", job_id="7",
               title="Data Co-op", url="https://jobs.lever.co/acme/7")
    tracker_import.run_import(cfg, _one_row_csv(tmp_path, "2026-07-06,Acme,Data Co-op,x,7,applied,"))
    row = _rows(cfg)[0]
    assert row["posting_key"] == "lever/acme/7"
    assert row["posting_url"] == "https://jobs.lever.co/acme/7"


def test_shared_url_prefers_the_ats_over_simplify(cfg, tmp_path):
    url = "https://boards.greenhouse.io/later/8604"
    insert_job(cfg, ats="greenhouse", company="later", company_name="Later", job_id="8604",
               title="AI Co-op", url=url)
    insert_job(cfg, ats="simplify", company="later", company_name="Later", job_id="abc",
               title="AI Co-op", url=url)
    tracker_import.run_import(cfg, _one_row_csv(tmp_path, f"2026-07-06,Later,AI Co-op,x,{url},applied,"))
    assert _rows(cfg)[0]["posting_key"] == "greenhouse/later/8604"


def test_unmatched_bare_id_is_kept_in_notes(cfg, tmp_path):
    tracker_import.run_import(cfg, _one_row_csv(tmp_path, "2026-07-06,Umbrella,Co-op,x,P-9999,OA,met them"))
    row = _rows(cfg)[0]
    assert row["posting_key"] is None
    assert row["notes"] == "[posting: P-9999] met them"


def test_backfill_reads_applied_rows_of_every_source(cfg, tmp_path):
    insert_job(cfg, ats="demo", company="acme", company_name="Acme Corp", job_id="100",
               title="Data Intern", url="http://x/100")
    insert_job(cfg, ats="other", company="acme", company_name="Other Co", job_id="100",
               title="Data Intern", url="http://y/100")
    _autoapply_applied(cfg, "100", "2026-10-21T18:00:00+00:00", source="demo")
    s = tracker_import.run_import(cfg, _empty_csv(tmp_path))
    assert [(b["company"], b["date_source"]) for b in s["backfilled"]] == [("Acme Corp", "autoapply")]
    assert {r["posting_key"] for r in _rows(cfg)} == {"demo/acme/100"}


def test_backfill_skips_an_applied_row_with_no_job(cfg, tmp_path):
    _autoapply_applied(cfg, "404", "2026-10-21T18:00:00+00:00", source="demo")
    s = tracker_import.run_import(cfg, _empty_csv(tmp_path))
    assert s["backfill_skipped"] == ["404"] and _rows(cfg) == []


def test_rank_covers_every_status():
    assert set(tracker_import._RANK) == set(apps.STATUSES)


def test_import_closed_row_gets_no_applied_at(seeded, tmp_path):
    p = tmp_path / "closed.csv"
    p.write_text("date,company,role,source,posting_id_or_url,status,notes\n"
                 "2026-09-10,Acme,SWE Intern,jobwatch:greenhouse,http://x/1,closed,\n")
    tracker_import.run_import(seeded, str(p))
    row = _by(_rows(seeded), "Acme")[0]
    assert row["status"] == "closed" and row["applied_at"] is None
