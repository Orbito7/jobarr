"""The on/off switch: the job store's plugin_state table, what reads it, and what off hides."""

from __future__ import annotations

import sqlite3

from jobarr import db, plugins
from jobarr.app import create_app
from jobarr.feed import db as feed_db
from tests.conftest import insert_job, switch_plugin


def test_no_row_means_on(cfg):
    assert plugins.enabled(cfg, "greenhouse") and plugins.disabled(cfg) == set()


def test_a_missing_file_or_table_means_on(cfg, tmp_path):
    import dataclasses
    assert plugins.disabled(dataclasses.replace(cfg, db_path=str(tmp_path / "none.db"))) == set()
    bare = tmp_path / "bare.db"
    sqlite3.connect(bare).close()
    assert plugins.disabled(dataclasses.replace(cfg, db_path=str(bare))) == set()


def test_a_store_that_cannot_be_read_logs_one_warning_and_means_on(cfg, tmp_path, caplog, monkeypatch):
    import logging
    switch_plugin(cfg, "greenhouse", False)
    real = sqlite3.connect

    def locked(*a, **k):
        conn = real(*a, **k)

        class Conn:
            def execute(self, sql, *args):
                if "WHERE enabled = 0" in sql:
                    raise sqlite3.OperationalError("database is locked")
                return conn.execute(sql, *args)

            def close(self):
                conn.close()
        return Conn()
    monkeypatch.setattr(sqlite3, "connect", locked)
    with caplog.at_level(logging.WARNING, logger="jobarr.plugins"):
        assert plugins.disabled(cfg) == set()
    [rec] = caplog.records
    assert "database is locked" in rec.getMessage() and cfg.db_path in rec.getMessage()


def test_a_missing_switch_table_is_quiet(cfg, tmp_path, caplog):
    import dataclasses
    import logging
    bare = tmp_path / "bare2.db"
    sqlite3.connect(bare).close()
    with caplog.at_level(logging.WARNING, logger="jobarr.plugins"):
        assert plugins.disabled(dataclasses.replace(cfg, db_path=str(bare))) == set()
    assert not caplog.records


def test_the_first_handle_is_closed_before_the_fallback(cfg, monkeypatch):
    switch_plugin(cfg, "greenhouse", False)
    real = sqlite3.connect
    opened = []

    class Conn:
        def __init__(self, conn, ro):
            self.conn, self.ro, self.closed = conn, ro, False

        def execute(self, sql, *args):
            if self.ro and "SELECT 1 FROM" in sql:
                raise sqlite3.OperationalError("unable to open database file")
            return self.conn.execute(sql, *args)

        def close(self):
            self.closed = True
            self.conn.close()

    def spy(*a, **k):
        c = Conn(real(*a, **k), "mode=ro" in str(a[0]))
        opened.append(c)
        return c
    monkeypatch.setattr(sqlite3, "connect", spy)
    assert plugins.disabled(cfg) == {"greenhouse"}
    assert len(opened) == 2 and all(c.closed for c in opened)


def test_switch_round_trip(cfg):
    switch_plugin(cfg, "greenhouse", False)
    assert not plugins.enabled(cfg, "greenhouse") and plugins.enabled(cfg, "lever")
    assert plugins.disabled(cfg) == {"greenhouse"}
    switch_plugin(cfg, "greenhouse", True)
    assert plugins.disabled(cfg) == set()
    conn = db.write_conn(cfg.db_path)
    try:
        assert feed_db.disabled_plugins(conn) == set()
        assert conn.execute("SELECT COUNT(*) FROM plugin_state").fetchone()[0] == 1  # upsert
    finally:
        conn.close()


def test_jobs_list_hides_an_off_plugins_jobs(cfg, builtins):
    insert_job(cfg)
    insert_job(cfg, ats="lever", company="zed", company_name="Zed", job_id="9", title="Other")
    app = create_app(cfg)
    c = app.test_client()

    def listed():
        d = c.get("/api/jobs?within=all&us=all").get_json()
        return {j["ats"] for j in d["rows"]}, d["total"]

    assert listed() == ({"greenhouse", "lever"}, 2)
    switch_plugin(cfg, "lever", False)
    assert listed() == ({"greenhouse"}, 1)


def test_config_lists_plugins_with_abilities(cfg, builtins):
    switch_plugin(cfg, "ashby", False)
    d = create_app(cfg).test_client().get("/api/config").get_json()
    by = {p["key"]: p for p in d["plugins"]}
    assert list(by) == list(plugins.BUILTIN)
    assert by["ashby"] == {"key": "ashby", "label": by["ashby"]["label"], "builtin": True,
                           "enabled": False, "abilities": ["board"], "issues": []}
    assert by["greenhouse"]["enabled"] is True
