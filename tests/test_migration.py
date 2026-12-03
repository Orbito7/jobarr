"""user_status migration is idempotent (running startup twice doesn't error)."""

from jobarr import db


def test_migration_adds_column_once_then_noop(cfg):
    # First run adds the column, second run is a no-op.
    assert db.migrate(cfg.db_path) is True
    assert db.migrate(cfg.db_path) is False
    # Column is present and defaults to ''.
    conn = db.read_conn(cfg.db_path)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
        assert "user_status" in cols
    finally:
        conn.close()


def test_update_user_status_roundtrip(cfg):
    db.migrate(cfg.db_path)
    conn = db.write_conn(cfg.db_path)
    conn.execute(
        "INSERT INTO jobs (ats, company, company_name, job_id, title, url, "
        "first_seen, last_seen) VALUES "
        "('greenhouse','acme','Acme','1','SWE','http://x','2026-07-01','2026-07-01')"
    )
    conn.commit()
    conn.close()

    db.update_user_status(cfg.db_path, "greenhouse", "acme", "1", "applied")
    conn = db.read_conn(cfg.db_path)
    row = db.get_job(conn, "greenhouse", "acme", "1")
    assert row["user_status"] == "applied"
    conn.close()


def test_set_if_untouched_only_changes_blank(cfg):
    db.migrate(cfg.db_path)
    conn = db.write_conn(cfg.db_path)
    conn.execute(
        "INSERT INTO jobs (ats, company, company_name, job_id, title, url, "
        "first_seen, last_seen, user_status) VALUES "
        "('greenhouse','acme','Acme','1','SWE','http://x','2026-07-01','2026-07-01','')"
    )
    conn.commit()
    conn.close()

    assert db.set_user_status_if_untouched(cfg.db_path, "greenhouse", "acme", "1", "interested") is True
    # Second call is a no-op because it's no longer untouched.
    assert db.set_user_status_if_untouched(cfg.db_path, "greenhouse", "acme", "1", "interested") is False

    db.update_user_status(cfg.db_path, "greenhouse", "acme", "1", "applied")
    assert db.set_user_status_if_untouched(cfg.db_path, "greenhouse", "acme", "1", "interested") is False
