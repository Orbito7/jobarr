import dataclasses
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from jobarr import plugin_api, plugins
from jobarr.plugins import Loaded, PluginError, call, load

ROOT = Path(__file__).resolve().parents[1]

PLUGIN_SRC = textwrap.dedent('''
    class A:
        api = 2
        key = "demo"
        label = "Demo"
        def ingest(self, payload):
            return payload
    PLUGIN = A()
''')


def cfg_for(cfg, tmp_path, *bodies, **settings):
    """cfg whose adapters_dir holds one package per body, named a0, a1, ..."""
    root = tmp_path / "adapters"
    for i, body in enumerate(bodies):
        d = root / f"a{i}"
        d.mkdir(parents=True)
        (d / "__init__.py").write_text(body)
    return dataclasses.replace(cfg, adapters_dir=str(root), **settings)


def test_loads_the_demo_plugin(demo):
    reg = load(demo)
    assert reg.keys() == ["demo"] and reg.errors == []
    assert reg.get("demo").label == "Demo"
    assert plugins.current() is reg


def test_registry_is_empty_before_load():
    assert plugins.current().keys() == []


def test_missing_folder_means_no_adapters(cfg, tmp_path):
    reg = load(dataclasses.replace(cfg, adapters_dir=str(tmp_path / "nope")))
    assert reg.keys() == [] and reg.errors == []


@pytest.mark.parametrize("body,reason", [
    ("raise RuntimeError('boom')", "Import failed: RuntimeError: boom"),
    ("X = 1", "No PLUGIN object."),
    (PLUGIN_SRC.replace("api = 2", "api = 3"), "Needs plug-in API 3; this Jobarr supports 2."),
    (PLUGIN_SRC.replace('key = "demo"', 'key = "Bad Key"'), "Bad key."),
    (PLUGIN_SRC.replace('key = "demo"', 'key = "runs"'), "Bad key."),
    (PLUGIN_SRC.replace('key = "demo"', 'key = "ping"'), "Bad key."),
    (PLUGIN_SRC.replace('key = "demo"', 'key = "x"'), "Bad key."),
    (PLUGIN_SRC.replace('label = "Demo"', ""), "Missing label."),
])
def test_bad_adapter_is_skipped_with_a_reason(cfg, tmp_path, body, reason):
    reg = load(cfg_for(cfg, tmp_path, body))
    assert reg.keys() == [] and reg.errors == [{"name": "a0", "reason": reason}]


@pytest.mark.parametrize("aliases", ["badge.png", ("../badge.png",), ("badge.png\n",),
                                    ("resume.pdf",), (7,)])
def test_invalid_footer_aliases_are_rejected(cfg, tmp_path, aliases):
    body = PLUGIN_SRC + f"PLUGIN.footer_aliases = {aliases!r}\n"
    reg = load(cfg_for(cfg, tmp_path, body))
    assert reg.keys() == []
    assert reg.errors == [{"name": "a0", "reason": "Bad footer_aliases: plain file names ending in .png."}]


def test_footer_aliases_are_unique_and_follow_load_order(cfg, tmp_path):
    first = PLUGIN_SRC + 'PLUGIN.footer_aliases = ("badge.png", "footer.png", "mark.png")\n'
    second = PLUGIN_SRC.replace('"demo"', '"other"') + 'PLUGIN.footer_aliases = ["mark.png", "logo.png"]\n'
    reg = load(cfg_for(cfg, tmp_path, first, second))
    assert reg.errors == []
    assert plugins.footer_aliases() == ("badge.png", "mark.png", "logo.png")


def test_one_bad_adapter_does_not_stop_a_good_one(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, "raise RuntimeError('boom')", PLUGIN_SRC))
    assert reg.keys() == ["demo"] and [e["name"] for e in reg.errors] == ["a0"]


def test_duplicate_key(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC, PLUGIN_SRC))
    assert reg.keys() == ["demo"]
    assert reg.errors == [{"name": "a1", "reason": 'Key "demo" is already loaded.'}]


def test_folder_without_init_is_ignored(cfg, tmp_path):
    c = cfg_for(cfg, tmp_path, PLUGIN_SRC)
    (tmp_path / "adapters" / "notes").mkdir()
    assert load(c).errors == []


def test_settings_are_handed_over(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC, adapters={"demo": {"base_url": "https://x"}}))
    assert reg.get("demo").settings == {"base_url": "https://x"}
    assert plugin_api.settings("demo") == {"base_url": "https://x"}
    assert plugin_api.settings("other") == {}


def test_settings_fall_back_to_a_top_level_section(cfg, tmp_path):
    c = cfg_for(cfg, tmp_path, PLUGIN_SRC, raw={"demo": {"enabled": True}})
    assert load(c).get("demo").settings == {"enabled": True}


def test_config_accessor(cfg, tmp_path):
    with pytest.raises(RuntimeError):
        plugin_api.config()
    c = cfg_for(cfg, tmp_path, PLUGIN_SRC)
    load(c)
    assert plugin_api.config() is c


def test_core_does_not_mutate_the_adapter(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC, adapters={"demo": {"a": 1}}))
    assert not hasattr(reg.get("demo").plugin, "settings")


def test_call_returns_default_for_a_missing_member():
    class A:
        def hi(self, x):
            return x * 2
    loaded = Loaded("k", "K", A(), {})
    assert call(loaded, "hi", 2) == 4
    assert call(loaded, "nope", 2) is None
    assert call(loaded, "nope", default="d") == "d"
    assert plugins.attr(loaded, "requires_footer", False) is False


def test_demo_ingest_and_describe(demo):
    a = load(demo).get("demo").plugin
    job = a.ingest({"job_id": "1", "company": "acme", "organization": "Acme", "title": "Dev",
                    "url": "https://x/1", "description": "d", "deadline": "2026-12-01", "ref": "R1"})
    assert job["extra"] == {"deadline": "2026-12-01", "ref": "R1"}
    assert a.describe(job) == {"ref": "R1", "deadline": "2026-12-01"}
    bare = a.ingest({"job_id": "1", "company": "a", "organization": "A", "title": "T",
                     "url": "https://x/u", "description": "d"})
    assert bare["extra"] == {} and a.describe(bare) == {}
    with pytest.raises(PluginError) as e:
        a.ingest({"job_id": "1"})
    assert e.value.status == 400


def test_demo_plugin_imports_without_flask_or_the_feed():
    code = textwrap.dedent(f'''
        import sys
        sys.modules["jobarr.feed"] = None
        sys.modules["requests"] = None
        sys.modules["flask"] = None
        from jobarr.config import Config
        from jobarr import plugins
        class C: adapters_dir = {str(ROOT / "examples" / "adapter-demo")!r}; adapters = {{}}; raw = {{}}
        reg = plugins.load(C())
        assert reg.keys() == [*plugins.BUILTIN, "demo"] and not reg.errors, reg.errors
        import jobarr.plugin_api
        assert "flask" not in [m for m, v in sys.modules.items() if v is not None]
    ''')
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_plugin_api_names():
    assert set(plugin_api.__all__) == {
        "PluginError", "get_job", "job_state", "run_pdfs", "get_run", "profile",
        "doc_prefix", "set_job_status", "connect", "import_autopilot_rows", "settings", "config",
        "current_run", "Job", "PartialFetch", "get_json", "get_text", "post_json", "HttpError",
        "strip_html", "remember_answer"}
    for n in plugin_api.__all__:
        assert hasattr(plugin_api, n)


def test_import_autopilot_rows_inserts_under_the_source(cfg):
    from jobarr import autopilot, runs
    conn = runs.connect(cfg.runs.runs_db)
    try:
        rows = [{"posting_id": "9", "requested_at": "t", "status": "pending", "updated_at": "t"}]
        assert plugin_api.import_autopilot_rows(conn, "demo", rows) == 1
        assert autopilot.get_row(conn, "demo", "9")["status"] == "pending"
    finally:
        conn.close()


def test_get_job_returns_extra(cfg):
    from tests.conftest import insert_job
    insert_job(cfg, ats="demo", company="acme", job_id="d1",
               raw=json.dumps({"demo": {"ref": "R1"}, "other": 1}))
    insert_job(cfg, ats="demo", company="acme", job_id="d2", raw="{}")
    j = plugin_api.get_job(cfg, "demo", "d1")
    assert j["extra"] == {"ref": "R1"} and j["raw"]["other"] == 1 and j["title"]
    assert plugin_api.get_job(cfg, "demo", "d2")["extra"] == {}
    assert plugin_api.get_job(cfg, "demo", "nope") is None
    assert plugin_api.get_job(cfg, "greenhouse", "d1") is None


def test_get_job_without_a_db(cfg, tmp_path):
    assert plugin_api.get_job(dataclasses.replace(cfg, db_path=str(tmp_path / "x.db")), "demo", "1") is None


# ---------------------------------------------------------------- start + migrate

MIGRATING_SRC = textwrap.dedent('''
    class A:
        api = 2
        key = "demo"
        label = "Demo"
        def ingest(self, payload):
            return payload
        def migrate(self, conn):
            assert conn.in_transaction
            conn.execute("CREATE TABLE IF NOT EXISTS demo_things (id INTEGER PRIMARY KEY)")
            conn.execute("INSERT INTO demo_things DEFAULT VALUES")
    PLUGIN = A()
''')


def _tables(cfg):
    from jobarr import runs
    conn = runs.connect(cfg.runs.runs_db)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def test_start_runs_migrate_in_a_transaction(cfg, tmp_path):
    c = cfg_for(cfg, tmp_path, MIGRATING_SRC)
    reg = plugins.start(c)
    assert reg.keys() == ["demo"] and reg.errors == []
    assert "demo_things" in _tables(c)


def test_migration_failure_unloads_the_adapter(cfg, tmp_path):
    body = MIGRATING_SRC.replace('conn.execute("INSERT INTO demo_things DEFAULT VALUES")',
                                 'raise RuntimeError("boom")')
    c = cfg_for(cfg, tmp_path, body)
    reg = plugins.start(c)
    assert reg.keys() == [] and plugins.current() is reg
    assert reg.errors == [{"name": "demo", "reason": "Migration failed: boom"}]
    assert "demo_things" not in _tables(c), "the failed migration is rolled back"


def test_start_without_migrate_opens_no_db(demo):
    reg = plugins.start(demo)
    assert reg.keys() == ["demo"]
    assert not Path(demo.runs.runs_db).exists()


def test_summary_line(demo, cfg):
    assert plugins.summary(load(demo)) == "plugins: demo (Demo)"
    assert plugins.summary(load(cfg)) == "plugins: none"


def test_requires_footer_follows_the_loaded_adapter(cfg, tmp_path):
    body = PLUGIN_SRC.replace('label = "Demo"', 'label = "Demo"\n    requires_footer = True')
    assert plugins.requires_footer("demo") is False, "not loaded"
    load(cfg_for(cfg, tmp_path, body))
    assert plugins.requires_footer("demo") is True
    assert plugins.requires_footer("greenhouse") is False and plugins.requires_footer(None) is False


def test_demo_does_not_require_the_footer(demo):
    load(demo)
    assert plugins.requires_footer("demo") is False


def test_reserved_keys_include_x():
    from jobarr.plugins import RESERVED_KEYS
    assert set(RESERVED_KEYS) == {"runs", "ping", "x"}


# ---------------------------------------------------------------- set in config, not loaded


def test_an_adapter_set_in_config_but_missing_is_an_error(cfg, tmp_path):
    """`adapters.<key>` names an adapter the folder doesn't hold: logged and shown, not silent."""
    c = dataclasses.replace(cfg, adapters_dir=str(tmp_path / "none"),
                            adapters={"board": {"base_url": "https://x"}})
    reg = load(c)
    assert reg.keys() == []
    assert reg.errors == [{"name": "board", "reason":
                           f"It is set in the config, but the folder {tmp_path / 'none'} has no plug-in for it."}]


def test_an_enabled_top_level_section_counts_as_set(cfg, tmp_path):
    c = dataclasses.replace(cfg, adapters_dir=str(tmp_path / "none"),
                            raw={"board": {"enabled": True}, "other": {"enabled": False},
                                 "jobhub": {"enabled": True}, "flat": "x"})
    assert [e["name"] for e in load(c).errors] == ["board"]


def test_a_loaded_adapter_set_in_config_is_no_error(demo):
    c = dataclasses.replace(demo, adapters={"demo": {}}, raw={"demo": {"enabled": True}})
    reg = load(c)
    assert reg.keys() == ["demo"] and reg.errors == []


def test_start_logs_a_missing_adapter(cfg, tmp_path, capsys):
    c = dataclasses.replace(cfg, adapters_dir=str(tmp_path / "none"), adapters={"board": {}})
    plugins.start(c)
    err = capsys.readouterr().err
    assert "plugins: none" in err and "plugin board not loaded: It is set in the config" in err


def test_footer_fails_closed_for_a_source_whose_adapter_did_not_load(cfg, tmp_path):
    """Its jobs may need the footer: without the adapter to say, they get it."""
    c = cfg_for(cfg, tmp_path, "raise RuntimeError('boom')")  # folder a0
    load(dataclasses.replace(c, adapters={"board": {}}))
    assert plugins.requires_footer("board") is True
    assert plugins.requires_footer("a0") is True
    assert plugins.requires_footer("greenhouse") is False


def test_config_reports_a_missing_adapter(cfg, tmp_path):
    from jobarr.app import create_app
    c = dataclasses.replace(cfg, adapters_dir=str(tmp_path / "none"), adapters={"board": {}})
    data = create_app(c).test_client().get("/api/config").get_json()
    assert [e["name"] for e in data["plugin_errors"]] == ["board"]


# ---------------------------------------------------------------- version 2


def test_v1_package_is_refused(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC.replace("api = 2", "api = 1")))
    assert reg.keys() == []
    assert reg.errors == [{"name": "a0", "reason": "Needs plug-in API 1; this Jobarr supports 2."}]


def test_plugin_with_only_api_key_label_loads(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC.replace("def ingest", "def other")))
    assert reg.keys() == ["demo"] and reg.errors == []
    got = reg.get("demo")
    assert not plugins.is_board(got) and not plugins.is_extension(got)
    assert reg.boards() == [] and reg.extension_sources() == []


def test_module_and_folder_naming(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC))
    got = reg.get("demo")
    assert got.package == "jobarr_plugin_a0" and got.folder == "a0" and got.builtin is False


def test_addon_with_a_builtin_key_is_refused(cfg, tmp_path, monkeypatch):
    pkg = tmp_path / "fakebuiltins"
    (pkg / "demo").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "demo" / "__init__.py").write_text(PLUGIN_SRC.replace("def ingest", "def fetch"))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(plugins, "BUILTIN_PACKAGE", "fakebuiltins")
    monkeypatch.setattr(plugins, "BUILTIN", ("demo",))
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC))
    assert reg.keys() == ["demo"]
    kept = reg.get("demo")
    assert kept.builtin is True and kept.folder == "" and plugins.is_board(kept)
    assert reg.errors == [{"name": "a0", "reason": 'Key "demo" is already loaded.'}]
    assert [x.key for x in reg.boards()] == ["demo"]


def test_builtin_false_skips_the_builtins(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(plugins, "BUILTIN", ("nothere",))
    assert load(cfg, builtin=False).errors == []
    assert [e["name"] for e in load(cfg).errors] == ["nothere"]


def test_summary_line():
    assert plugins.summary(plugins.Registry()).startswith("plugins: ")


def test_autopilot_defaults_to_off(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, PLUGIN_SRC))
    got = reg.get("demo")
    assert plugins.is_extension(got) and plugins.is_apply(got) is False
    on = load(cfg_for(cfg, tmp_path / "on", PLUGIN_SRC.replace('label = "Demo"', 'label = "Demo"\n    autopilot = True')))
    assert plugins.is_apply(on.get("demo")) is True


def test_a_board_is_never_an_apply_source():
    class B:
        key, label, autopilot = "b", "B", True
        def fetch(self, *a):
            return []
    assert plugins.is_apply(Loaded("b", "B", B(), {})) is False


def test_uses_filters_defaults_to_has_fetch():
    class Board:
        def fetch(self, *a):
            return []
    class Ext:
        def ingest(self, p):
            return p
    class Pinned(Ext):
        uses_filters = True
    assert plugins.uses_filters(Loaded("b", "B", Board(), {})) is True
    assert plugins.uses_filters(Loaded("e", "E", Ext(), {})) is False
    assert plugins.uses_filters(Loaded("e", "E", Pinned(), {})) is True


# ---------------------------------------------------------------- companions (`extends`)
COMPANION_SRC = textwrap.dedent('''
    class A:
        api = 2
        key = "companion"
        label = "Companion"
        extends = {extends}
        autopilot = {autopilot}
        hints = {{"after_apply": "done"}}
        def ingest(self, payload, source=None):
            return payload
        def describe(self, job):
            return {{"ref": "R"}}
    PLUGIN = A()
''')


def _companion(extends='("greenhouse", "lever")', autopilot="True"):
    return COMPANION_SRC.format(extends=extends, autopilot=autopilot)


def test_companion_is_attached_to_each_target(builtins, cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, _companion()))
    assert reg.errors == []
    comp = reg.get("companion")
    for key in ("greenhouse", "lever"):
        assert reg.get(key).companion is comp
    assert reg.get("ashby").companion is None and comp.companion is None
    assert reg.get("greenhouse").builtin and reg.get("greenhouse").key == "greenhouse"


@pytest.mark.parametrize("extends", ['"ashby"', '["ashby"]', '("ashby",)'])
def test_extends_may_be_a_string_or_a_sequence(builtins, cfg, tmp_path, extends):
    reg = load(cfg_for(cfg, tmp_path, _companion(extends)))
    assert reg.errors == [] and reg.get("ashby").companion is reg.get("companion")


@pytest.mark.parametrize("extends", ['""', "()", "[]", "42", '(1,)', '("Bad Key",)', '{"ashby"}',
                                     '("ashby", None)'])
def test_bad_extends_is_rejected(builtins, cfg, tmp_path, extends):
    reg = load(cfg_for(cfg, tmp_path, _companion(extends)))
    assert reg.get("companion") is None
    assert [e["name"] for e in reg.errors] == ["a0"] and "extends" in reg.errors[0]["reason"]
    assert all(reg.get(k).companion is None for k in plugins.BUILTIN)


def test_extends_unknown_or_non_builtin_target_is_an_error(builtins, cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, _companion('("greenhouse", "nosuch")')))
    assert reg.get("greenhouse").companion is reg.get("companion")  # the valid target still works
    assert len(reg.errors) == 1 and 'extends "nosuch"' in reg.errors[0]["reason"]
    assert "not a loaded built-in" in reg.errors[0]["reason"]
    # another external plug-in is not a built-in either
    reg = load(cfg_for(cfg, tmp_path / "b", PLUGIN_SRC, _companion('("demo",)')))
    assert reg.get("demo").companion is None
    assert "not a loaded built-in" in reg.errors[0]["reason"]


def test_a_second_companion_for_the_same_target_is_an_error(builtins, cfg, tmp_path):
    second = _companion('("lever", "ashby")').replace('"companion"', '"otherapply"')
    reg = load(cfg_for(cfg, tmp_path, _companion('("lever",)'), second))
    assert reg.get("lever").companion.key == "companion"
    assert reg.get("ashby").companion.key == "otherapply"
    assert len(reg.errors) == 1
    assert 'extends "lever"' in reg.errors[0]["reason"] and "companion" in reg.errors[0]["reason"]


def test_a_companion_cannot_reuse_a_builtin_key(builtins, cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, _companion().replace('"companion"', '"greenhouse"')))
    assert reg.errors == [{"name": "a0", "reason": 'Key "greenhouse" is already loaded.'}]
    assert all(reg.get(k).companion is None for k in plugins.BUILTIN)


def test_a_loaded_without_builtins_has_no_target(cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, _companion('("greenhouse",)')), builtin=False)
    assert reg.keys() == ["companion"] and "not a loaded built-in" in reg.errors[0]["reason"]


def test_is_extension_and_is_apply_follow_the_companion(builtins, cfg, tmp_path):
    plain = load(cfg)
    assert not plugins.is_extension(plain.get("greenhouse"))
    assert not plugins.is_apply(plain.get("greenhouse"))
    reg = load(cfg_for(cfg, tmp_path, _companion()))
    gh = reg.get("greenhouse")
    assert plugins.is_extension(gh) and plugins.is_apply(gh) and plugins.is_board(gh)
    assert not plugins.is_extension(reg.get("workday"))
    assert "greenhouse" in [x.key for x in reg.extension_sources()]
    assert "workday" not in [x.key for x in reg.extension_sources()]


def test_a_companion_without_autopilot_is_an_extension_not_an_apply(builtins, cfg, tmp_path):
    reg = load(cfg_for(cfg, tmp_path, _companion(autopilot="False")))
    gh = reg.get("greenhouse")
    assert plugins.is_extension(gh) and not plugins.is_apply(gh)


def test_a_companion_without_ingest_is_no_extension(builtins, cfg, tmp_path):
    body = _companion().replace("def ingest", "def not_ingest")
    gh = load(cfg_for(cfg, tmp_path, body)).get("greenhouse")
    assert gh.companion is not None and not plugins.is_extension(gh) and not plugins.is_apply(gh)


def test_call_and_attr_check_the_plugin_then_the_companion(builtins, cfg, tmp_path):
    gh = load(cfg_for(cfg, tmp_path, _companion())).get("greenhouse")
    assert call(gh, "describe", {}) == {"ref": "R"}  # from the companion
    assert plugins.attr(gh, "hints") == {"after_apply": "done"}
    assert plugins.attr(gh, "label_nothing", "dflt") == "dflt"
    assert plugins.attr(gh, "needs_target", "dflt") is not None  # the plug-in's own wins
    assert plugins.describe(gh, {"job_id": "1", "raw": "{}", "ats": "greenhouse"})["ref"] == "R"
    # the built-in's own member wins over the companion's
    assert call(gh, "detect", "https://boards.greenhouse.io/acme") is not None


def test_enabled_needs_the_companion_on_too(builtins, cfg, tmp_path):
    from tests.conftest import switch_plugin
    c = cfg_for(cfg, tmp_path, _companion())
    gh = load(c).get("greenhouse")
    assert plugins.enabled(c, "greenhouse", gh) and plugins.enabled(c, "greenhouse")
    switch_plugin(c, "companion", False)
    assert not plugins.enabled(c, "greenhouse", gh) and not plugins.enabled(c, "greenhouse")
    assert plugins.enabled(c, "lever", load(c).get("lever")) is False  # lever shares the companion
    assert plugins.enabled(c, "workday")
    switch_plugin(c, "companion", True)
    switch_plugin(c, "greenhouse", False)
    assert not plugins.enabled(c, "greenhouse", gh) and plugins.enabled(c, "lever")


def test_a_companion_that_fails_migration_is_detached(builtins, cfg, tmp_path):
    body = _companion().replace("def describe", "def migrate(self, conn):\n        raise RuntimeError('no')\n    def describe")
    c = cfg_for(cfg, tmp_path, body)
    reg = plugins.load(c)
    assert reg.get("greenhouse").companion is not None
    plugins.migrate(reg)
    assert reg.get("companion") is None
    assert all(reg.get(k).companion is None for k in plugins.BUILTIN)
    assert any("Migration failed" in e["reason"] for e in reg.errors)


# ---------------------------------------------------- setup_issues and apply_url
def test_get_plugins_lists_setup_issues(cfg):
    from tests.conftest import with_adapter
    from jobarr.app import create_app
    c = with_adapter(cfg, "needy", '''
        def setup_issues(self, cfg):
            return [{"message": "Missing city", "link": "/profile", "action": "Open Profile"},
                    {"message": ""}, "junk"]
    ''')
    c = with_adapter(c, "fine")
    c = with_adapter(c, "broken", '''
        def setup_issues(self, cfg):
            raise RuntimeError("boom")
    ''')
    app = create_app(c)
    app.config["TESTING"] = True
    got = app.test_client().get("/api/plugins").get_json()["plugins"]
    by = {p["key"]: p for p in got}
    assert by["needy"]["issues"] == [{"message": "Missing city", "link": "/profile", "action": "Open Profile"}]
    assert by["fine"]["issues"] == [] and by["broken"]["issues"] == []
    # the same list rides on /api/config for the Settings page
    conf = app.test_client().get("/api/config").get_json()["plugins"]
    assert {p["key"]: p["issues"] for p in conf}["needy"][0]["message"] == "Missing city"


def test_demo_lists_its_setup_issue_until_a_profile_is_saved(client_with_demo, demo, with_profile):
    got = client_with_demo.get("/api/plugins").get_json()["plugins"]
    assert [p["key"] for p in got] == ["demo"] and got[0]["issues"] == []


def test_demo_without_a_profile_has_one_setup_issue(client_with_demo):
    got = client_with_demo.get("/api/plugins").get_json()["plugins"]
    assert [p["issues"] for p in got] == [[{"message": "Demo applies with your Profile. Save it first.",
                                            "link": "/profile", "action": "Open Profile"}]]
