"""Finds and checks plug-ins: the built-in ones (BUILTIN) and Python packages in
`cfg.adapters_dir` (see docs/plugins.md). Stdlib only: the worker has no Flask, and this
module must not import `jobarr.feed`. A bad plug-in is skipped with a reason; loading never
raises for one. What a plug-in can do is decided by the members it has (its abilities)."""

from __future__ import annotations

import importlib.util
import logging
import re
import sys
import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

SUPPORTED_API = (2,)
KEY_RE = re.compile(r"^[a-z][a-z0-9]{1,19}$")
# Keys that would shadow a core route under /api/ext/<key>/ (x: an adapter's own routes)
RESERVED_KEYS = ("runs", "ping", "x")
BUILTIN = ("greenhouse", "lever", "ashby", "workday", "simplify")  # keys of the plug-ins that ship in this package, loaded first, in this order
BUILTIN_PACKAGE = "jobarr.plugins"
# Another name for the footer image (`footer_aliases`): a plain file name, no folders.
FOOTER_ALIAS_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.png")

log = logging.getLogger("jobarr.plugins")


class PluginError(Exception):
    """A plug-in's way to refuse a payload: the message is shown to the user."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Loaded:
    key: str
    label: str
    plugin: Any
    settings: dict
    package: str = ""  # the module name its package was imported under (for its `web`)
    builtin: bool = False
    folder: str = ""  # the add-on folder name; "" for a built-in
    companion: Optional["Loaded"] = None  # an external plug-in that `extends` this built-in


@dataclass
class Registry:
    _by_key: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)  # [{"name": folder, "reason": str}]
    cfg: Any = None  # the Config it was loaded with (None before load)

    def get(self, key: str):
        return self._by_key.get(key)

    def keys(self) -> list[str]:
        return list(self._by_key)

    def all(self) -> list[Loaded]:
        return list(self._by_key.values())

    def boards(self) -> list["Loaded"]:
        """The plug-ins that fetch jobs themselves."""
        return [x for x in self._by_key.values() if is_board(x)]

    def extension_sources(self) -> list["Loaded"]:
        """The plug-ins that take jobs from the browser extension."""
        return [x for x in self._by_key.values() if is_extension(x)]


def is_board(loaded: Loaded) -> bool:
    return callable(getattr(loaded.plugin, "fetch", None))


def is_extension(loaded: Loaded) -> bool:
    """Takes jobs from the browser extension: it has `ingest`, or its companion does."""
    return callable(getattr(loaded.plugin, "ingest", None)) or (
        loaded.companion is not None and callable(getattr(loaded.companion.plugin, "ingest", None)))


def is_apply(loaded: Loaded) -> bool:
    """An extension source that asks for autopilot (`autopilot = True`; off by default),
    on the plug-in itself or on its companion."""
    return is_extension(loaded) and (
        getattr(loaded.plugin, "autopilot", False) is True
        or (loaded.companion is not None
            and getattr(loaded.companion.plugin, "autopilot", False) is True))


def uses_filters(loaded: Loaded) -> bool:
    """Whether filters.yml applies to its jobs: its own `uses_filters`, else whether it is a board."""
    flag = getattr(loaded.plugin, "uses_filters", None)
    return bool(flag) if flag is not None else is_board(loaded)


_current = Registry()


def current() -> Registry:
    """The registry `load` last built in this process (empty before any load)."""
    return _current


def reset() -> None:
    """Forget the loaded plug-ins (tests)."""
    global _current
    _current = Registry()


def _settings_for(cfg, key: str) -> dict:
    explicit = (getattr(cfg, "adapters", None) or {}).get(key)
    if isinstance(explicit, dict):
        return dict(explicit)
    top = (getattr(cfg, "raw", None) or {}).get(key)
    return dict(top) if isinstance(top, dict) else {}


def _import(folder: Path):
    name = f"jobarr_plugin_{folder.name}"
    spec = importlib.util.spec_from_file_location(
        name, folder / "__init__.py", submodule_search_locations=[str(folder)])
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {folder}")
    mod = importlib.util.module_from_spec(spec)
    # a reload (a new app in the same process) must not reuse an older copy's submodules
    for k in [k for k in sys.modules if k.startswith(name + ".")]:
        del sys.modules[k]
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        for k in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
            del sys.modules[k]
        raise
    return mod


def _check(plugin) -> str | None:
    """Why this PLUGIN can't be loaded, or None. No ability is required."""
    api = getattr(plugin, "api", None)
    if api not in SUPPORTED_API:
        return f"Needs plug-in API {api}; this Jobarr supports 2."
    key = getattr(plugin, "key", None)
    if not isinstance(key, str) or not KEY_RE.match(key) or key in RESERVED_KEYS:
        return "Bad key."
    if not getattr(plugin, "label", None):
        return "Missing label."
    aliases = getattr(plugin, "footer_aliases", ())
    if not isinstance(aliases, (tuple, list)) or not all(
            isinstance(a, str) and FOOTER_ALIAS_RE.fullmatch(a) for a in aliases):
        return "Bad footer_aliases: plain file names ending in .png."
    ext = getattr(plugin, "extends", None)
    if ext is not None:
        keys = (ext,) if isinstance(ext, str) else ext
        if not isinstance(keys, (tuple, list)) or not keys or not all(
                isinstance(k, str) and KEY_RE.match(k) for k in keys):
            return "Bad extends: a built-in key, or a tuple/list of built-in keys."
    return None


def extends_keys(plugin) -> tuple[str, ...]:
    """The built-in keys a plug-in extends (its `extends`, as a tuple; () when none)."""
    ext = getattr(plugin, "extends", None)
    return (ext,) if isinstance(ext, str) else tuple(ext or ())


def load(cfg, *, builtin: bool = True) -> Registry:
    """Import the built-in plug-ins (in BUILTIN order), then every package under
    cfg.adapters_dir (in name order), and make the result the process registry. Never raises
    for a bad plug-in: it lands in `errors`."""
    global _current
    reg = Registry(cfg=cfg)
    root = Path(cfg.adapters_dir) if cfg.adapters_dir else None  # None: built-ins only
    folders = []
    try:
        if root is not None and root.is_dir():
            folders = sorted((p for p in root.iterdir()
                              if p.is_dir() and not p.name.startswith((".", "_"))
                              and (p / "__init__.py").is_file()), key=lambda p: p.name)
    except OSError as e:
        reg.errors.append({"name": str(root), "reason": f"Import failed: {type(e).__name__}: {e}"})

    def fail(name: str, reason: str) -> None:
        reg.errors.append({"name": name, "reason": reason})
        log.warning("plugin %s not loaded: %s", name, reason)

    def add(name: str, mod, is_builtin: bool, folder: str) -> None:
        plugin = getattr(mod, "PLUGIN", None)
        if plugin is None:
            fail(name, "No PLUGIN object.")
            return
        reason = _check(plugin)
        if reason is None and plugin.key in reg._by_key:
            reason = f'Key "{plugin.key}" is already loaded.'
        if reason:
            fail(name, reason)
            return
        reg._by_key[plugin.key] = Loaded(plugin.key, str(plugin.label), plugin,
                                         _settings_for(cfg, plugin.key), mod.__name__,
                                         is_builtin, folder)
        log.info("plugin %s (%s) loaded", plugin.key, plugin.label)

    for key in (BUILTIN if builtin else ()):
        try:
            mod = importlib.import_module(f"{BUILTIN_PACKAGE}.{key}")
        except BaseException as e:  # noqa: BLE001 - a broken built-in must not stop Jobarr
            if isinstance(e, KeyboardInterrupt):
                raise
            fail(key, f"Import failed: {type(e).__name__}: {e}")
            continue
        add(key, mod, True, "")

    for folder in folders:
        try:
            mod = _import(folder)
        except BaseException as e:  # SystemExit from a bad plug-in must not stop Jobarr
            if isinstance(e, KeyboardInterrupt):
                raise
            fail(folder.name, f"Import failed: {type(e).__name__}: {e}")
            continue
        add(folder.name, mod, False, folder.name)
    # companions: an external plug-in with `extends` is wired onto each built-in it names
    for ext in [x for x in reg.all() if not x.builtin and extends_keys(x.plugin)]:
        for target in extends_keys(ext.plugin):
            base = reg._by_key.get(target)
            if base is None or not base.builtin:
                fail(ext.folder or ext.key,
                     f'extends "{target}", which is not a loaded built-in plug-in.')
            elif base.companion is not None:
                fail(ext.folder or ext.key,
                     f'extends "{target}", which already has the companion "{base.companion.key}".')
            else:
                reg._by_key[target] = dataclasses.replace(base, companion=ext)
    # a plug-in the config asks for but that isn't there is an error, not silence
    failed = {e["name"] for e in reg.errors}
    for key in _configured(cfg):
        if key not in reg._by_key and key not in failed:
            fail(key, f"It is set in the config, but the folder {root} has no plug-in for it.")
    _current = reg
    return reg


# Top-level config sections that are core's own (any other mapping may be an adapter's
# settings, read as the fallback for `adapters.<key>`).
CORE_SECTIONS = ("jobwatch", "workflow", "jobhunt", "tracker", "jobs_page", "jobhub", "adapters",
                 "jobarr", "feed")


def _configured(cfg) -> list[str]:
    """Keys the config asks for: every `adapters.<key>`, and every top-level section of
    another name that says `enabled: true`."""
    keys = list((getattr(cfg, "adapters", None) or {}).keys())
    for name, section in (getattr(cfg, "raw", None) or {}).items():
        if name not in CORE_SECTIONS and isinstance(section, dict) \
                and section.get("enabled") is True and name not in keys:
            keys.append(name)
    return keys


def migrate(reg: Registry) -> None:
    """Run each loaded plug-in's `migrate(conn)` once, each in its own transaction: an
    autocommit connection to jobhub.db inside BEGIN IMMEDIATE ... COMMIT (the adapter
    opens no transaction of its own). A failure rolls back, unloads that adapter and
    records `Migration failed: <message>`."""
    pending = [a for a in reg.all() if callable(getattr(a.plugin, "migrate", None))]
    if not pending:
        return
    from .. import runs  # stdlib; imported here so loading alone never opens the DB
    conn = runs.connect(reg.cfg.runs.runs_db)
    try:
        for loaded in pending:
            try:
                conn.execute("BEGIN IMMEDIATE")
                loaded.plugin.migrate(conn)
                conn.execute("COMMIT")
            except Exception as e:  # noqa: BLE001 - one bad adapter must not stop Jobarr
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                del reg._by_key[loaded.key]
                for k, base in list(reg._by_key.items()):  # a companion that is gone is detached
                    if base.companion is not None and base.companion.key == loaded.key:
                        reg._by_key[k] = dataclasses.replace(base, companion=None)
                reason = f"Migration failed: {e}"
                reg.errors.append({"name": loaded.key, "reason": reason})
                log.warning("plugin %s not loaded: %s", loaded.key, reason)
    finally:
        conn.close()


def summary(reg: Registry) -> str:
    """One log line naming what loaded: `plugins: demo (Demo)`, or `plugins: none`."""
    names = ", ".join(f"{a.key} ({a.label})" for a in reg.all())
    return f"plugins: {names or 'none'}"


def start(cfg) -> Registry:
    """What the web app and the worker do at start: load, migrate, log one line each for
    what loaded and for each adapter that didn't."""
    reg = load(cfg)
    migrate(reg)
    print(summary(reg), file=sys.stderr, flush=True)
    for e in reg.errors:
        print(f"plugin {e['name']} not loaded: {e['reason']}", file=sys.stderr, flush=True)
    return reg


def disabled(cfg) -> set[str]:
    """Keys of the plug-ins the user turned off, read from the job store at `cfg.db_path`
    (read-only). A missing file or table means that everything is on."""
    import os
    import sqlite3
    path = getattr(cfg, "db_path", "")
    if not path or not os.path.isfile(path):
        return set()
    conn = None
    try:
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
            conn.execute("SELECT 1 FROM plugin_state LIMIT 1")
        except sqlite3.OperationalError:
            # a WAL database can refuse a read-only handle when no writer holds it open
            if conn is not None:
                conn.close()
            conn = sqlite3.connect(path, timeout=10)
        try:
            return {r[0] for r in conn.execute("SELECT key FROM plugin_state WHERE enabled = 0")}
        finally:
            conn.close()
    except sqlite3.Error as e:
        if "no such table" not in str(e):  # a store with no switch table yet is all on, quietly
            log.warning("could not read the plug-in switches from %s (%s); treating every "
                        "plug-in as on", path, e)
        return set()


def enabled(cfg, key: str, loaded: Optional[Loaded] = None) -> bool:
    """Whether the plug-in `key` is on. No row in the switch table means on. With a
    `loaded` that has a companion, the companion must be on too."""
    off = disabled(cfg)
    if key in off:
        return False
    if loaded is None:
        loaded = _current.get(key)
    return loaded is None or loaded.companion is None or loaded.companion.key not in off


def requires_footer(source) -> bool:
    """Whether a loaded adapter says its jobs' applications must carry the resume footer.
    Fails closed: a source whose adapter failed to load or is set in config but missing
    gets the footer, since nothing is there to say its jobs don't need it."""
    if not source:
        return False
    loaded = _current.get(source)
    if loaded is not None:
        return bool(attr(loaded, "requires_footer", False))
    return any(e.get("name") == source for e in _current.errors)


def footer_aliases(reg: Optional[Registry] = None) -> tuple[str, ...]:
    """Other file names the footer image is also staged under, from every loaded plug-in's
    `footer_aliases` (checked at load), in load order, without repeats or `footer.png`."""
    names: list[str] = []
    for loaded in (reg if reg is not None else _current).all():
        for name in attr(loaded, "footer_aliases", ()) or ():
            if name != "footer.png" and name not in names:
                names.append(name)
    return tuple(names)


def call(loaded: Loaded, name: str, *args, default=None):
    """The adapter's optional method `name` called with args, or `default` when it has none."""
    fn = getattr(loaded.plugin, name, None)
    if not callable(fn) and loaded.companion is not None:
        fn = getattr(loaded.companion.plugin, name, None)
    return fn(*args) if callable(fn) else default


def attr(loaded: Loaded, name: str, default=None):
    """The adapter's optional attribute (hints, requires_footer, ...), or `default`."""
    missing = object()
    got = getattr(loaded.plugin, name, missing)
    if got is missing and loaded.companion is not None:
        got = getattr(loaded.companion.plugin, name, missing)
    return default if got is missing else got


def setup_issues(loaded: Loaded, cfg) -> list[dict]:
    """What the plug-in's optional `setup_issues(cfg)` reports as still to set up, as
    [{"message", "link", "action"}] (link and action may be ""). [] when it has none, fails
    or returns junk: a bad plug-in must not break Settings."""
    try:
        got = call(loaded, "setup_issues", cfg, default=[])
    except Exception as e:  # noqa: BLE001
        log.warning("plugin %s setup_issues failed: %s", loaded.key, e)
        return []
    out = []
    for item in got if isinstance(got, (list, tuple)) else []:
        if isinstance(item, dict) and isinstance(item.get("message"), str) and item["message"].strip():
            link = item.get("link")
            action = item.get("action")
            out.append({"message": item["message"].strip(),
                        "link": link if isinstance(link, str) and link.startswith("/") else "",
                        "action": action.strip() if isinstance(action, str) else ""})
    return out


def apply_url(loaded: Optional[Loaded], job) -> Optional[str]:
    """The adapter's `apply_url(job)` for a stored job (a jobs row or dict), an http(s) link
    or None (no adapter, no hook, a failure or junk)."""
    if loaded is None or job is None:
        return None
    if "extra" not in (job.keys() if hasattr(job, "keys") else ()):
        job = stored_job(job)
    try:
        url = call(loaded, "apply_url", job, default=None)
    except Exception as e:  # noqa: BLE001 - a bad adapter must not break a list
        log.warning("plugin %s apply_url failed: %s", loaded.key, e)
        return None
    if isinstance(url, str) and url.strip().lower().startswith(("http://", "https://")):
        return url.strip()
    return None


def stored_job(row) -> dict:
    """A jobs row (sqlite Row or dict) as an adapter reads it: a dict with `raw` parsed and
    `extra` set to what the adapter keeps under raw[<its key>] ({} when none)."""
    import json
    d = dict(row)
    raw = d.get("raw")
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            raw = {}
    d["raw"] = raw if isinstance(raw, dict) else {}
    extra = d["raw"].get(d.get("ats"))
    d["extra"] = extra if isinstance(extra, dict) else {}
    return d


def describe(loaded: Optional[Loaded], job) -> dict:
    """{"ref", "deadline"} the adapter reads from a stored job (a jobs row or get_job's dict);
    both None without an adapter, a job, or when `describe` fails or returns junk."""
    out = {"ref": None, "deadline": None}
    if loaded is None or job is None:
        return out
    if "extra" not in (job.keys() if hasattr(job, "keys") else ()):
        job = stored_job(job)
    try:
        got = call(loaded, "describe", job, default={}) or {}
    except Exception as e:  # noqa: BLE001 - a bad adapter must not break a list
        log.warning("plugin %s describe failed: %s", loaded.key, e)
        return out
    if isinstance(got, dict):
        for k in out:
            if got.get(k):
                out[k] = str(got[k])
    return out
