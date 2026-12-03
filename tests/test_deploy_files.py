"""Static checks on the deploy files (no Docker needed)."""
import re

import pytest
import yaml

from jobarr.config import REPO_ROOT


COMPOSE = yaml.safe_load((REPO_ROOT / "deploy/compose.yaml").read_text())
TEXT = (REPO_ROOT / "deploy/compose.yaml").read_text()


def _target(volume):
    # "${VAR:-default}:/target[:ro]" -- the host side holds colons, so split
    # on the closing brace instead of on ":".
    return re.search(r"\}:(/[^:]+)", volume).group(1)


def test_no_machine_paths_in_compose():
    assert "/mnt/" not in TEXT


def test_project_name_is_jobarr():
    assert COMPOSE["name"] == "jobarr"


def test_build_context_is_the_repo_root():
    for name in ("jobarr", "claude-code", "feed"):
        assert COMPOSE["services"][name]["build"]["context"] == ".."


def test_feed_is_a_profile_and_off_by_default():
    assert COMPOSE["services"]["feed"]["profiles"] == ["feed"]
    assert "profiles" not in COMPOSE["services"]["jobarr"]
    assert "profiles" not in COMPOSE["services"]["claude-code"]


def test_port_binds_to_localhost_by_default():
    assert COMPOSE["services"]["jobarr"]["ports"] == ["${JOBARR_PUBLISH:-${JOBHUB_PUBLISH:-127.0.0.1:5050}}:5050"]


def test_both_app_services_mount_the_workspace():
    for name in ("jobarr", "claude-code"):
        targets = [_target(v) for v in COMPOSE["services"][name]["volumes"]]
        assert "/workflow/out" in targets and "/workflow/jobs" in targets
        assert "/workflow" not in targets  # the workflow files come from the image


def test_env_example_names_every_variable_compose_reads():
    # Every new name is shown in .env.example. An old name is only an inner fallback.
    example = (REPO_ROOT / "deploy/.env.example").read_text()
    names = set(re.findall(r"\$\{(JOBARR_[A-Z_]+|[A-Z_]+)", TEXT))
    new_names = {n for n in names if n.startswith("JOBARR_") or not n.startswith(("JOBHUB_", "JOBWATCH_"))}
    assert all(re.search(rf"^#? ?{n}=", example, re.M) for n in new_names), new_names
    assert not re.search(r"^#? ?(JOBHUB_|JOBWATCH_)\w+=", example, re.M)


# --- compose falls back to every old name (an old-names-only .env must keep working) ---

# Add-ons ship their own compose override under adapters/<name>/ (absent from a public checkout).
ADDON_COMPOSE = {str(f.relative_to(REPO_ROOT)): f.read_text()
                 for f in sorted((REPO_ROOT / "adapters").glob("*/compose.*.yml"))}
COMPOSE_FILES = {"deploy/compose.yaml": TEXT} | ADDON_COMPOSE


def _expr_end(s, i):
    """Index just past the `${...}` that starts at s[i], counting nested braces."""
    depth = 0
    for j in range(i, len(s)):
        if s.startswith("${", j):
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return j + 1
    raise ValueError("unclosed ${ in " + s)


def _interp(s, env):
    """Compose's ${VAR:-default} and ${VAR:?message}, nested. Unset and empty are the same."""
    out, i = "", 0
    while i < len(s):
        if not s.startswith("${", i):
            out, i = out + s[i], i + 1
            continue
        end = _expr_end(s, i)
        inner = s[i + 2:end - 1]
        m = re.match(r"([A-Z_]+)(:-|:\?)?", inner)
        name, op = m.group(1), m.group(2)
        rest = inner[m.end():]
        value = env.get(name, "")
        # Compose evaluates the default first, even when the variable has a value.
        default = _interp(rest, env) if op in (":-", ":?") else ""
        if value:
            out += value
        elif op == ":-":
            out += default
        elif op == ":?":
            raise ValueError(rest)
        i = end
    return out


def _expressions(text, nested=False):
    """Every top-level ${...} in text, as written. With `nested`, also each ${...} inside one."""
    found, i = [], 0
    while (i := text.find("${", i)) != -1:
        end = _expr_end(text, i)
        found.append(text[i:end])
        if nested:
            found += _expressions(text[i + 2:end - 1], nested=True)
        i = end
    return found


NEW_ONLY = "JOBARR_PLUGINS_SRC"  # born in Part 2: there is no old name to fall back to


def test_compose_falls_back_to_every_old_name():
    for path, text in COMPOSE_FILES.items():
        for expr in _expressions(text):
            name = re.match(r"\$\{([A-Z_]+)", expr).group(1)
            if name.startswith(("JOBHUB_", "JOBWATCH_")):
                raise AssertionError(f"{path}: bare old name {expr}")
            if name.startswith("JOBARR_") and name != NEW_ONLY:
                suffix = name[len("JOBARR_"):]
                old = "JOBWATCH_WEBHOOK" if suffix == "FEED_WEBHOOK" else "JOBHUB_" + suffix
                assert expr.startswith("${%s:-${%s" % (name, old)), f"{path}: {expr}"


def _services(text, env):
    return yaml.safe_load(_interp(text, env))["services"]


OLD_ENV = {"JOBHUB_PASSWORD": "pw", "JOBHUB_SECRET": "sec", "JOBWATCH_WEBHOOK": "hook",
           "JOBHUB_DATA_DIR": "/d", "JOBHUB_CONFIG_DIR": "/c", "JOBHUB_OUT_DIR": "/o",
           "JOBHUB_JOBS_DIR": "/j", "JOBHUB_CLAUDE_HOME": "/h", "JOBHUB_LOGS_DIR": "/l",
           "JOBHUB_SECRETS_DIR": "/s", "JOBHUB_PUBLISH": "10.0.0.5:5050",
           "JOBHUB_CONFIG": "/config/x.yml", "JOBHUB_EXTENSION_KEY": "ek",
           "JOBHUB_PRIVATE_WEBHOOK": "pw2"}


def test_old_names_only_env_gives_the_same_mounts_ports_and_values():
    s = _services(TEXT, OLD_ENV)
    assert s["jobarr"]["ports"] == ["10.0.0.5:5050:5050"]
    assert s["jobarr"]["volumes"] == ["/d:/data", "/c:/config:ro", "/o:/workflow/out",
                                      "/j:/workflow/jobs", "/l:/logs", "../data/adapters:/adapters:ro"]
    assert s["claude-code"]["volumes"] == ["/o:/workflow/out", "/j:/workflow/jobs", "/h:/home/claude",
                                           "/d:/data", "/c:/config:ro", "/l:/logs", "/s:/secrets:ro",
                                           "../data/adapters:/adapters:ro"]
    assert s["feed"]["volumes"] == ["/d:/data", "/c:/config", "/l:/logs", "../data/adapters:/adapters:ro"]
    for name in ("jobarr", "claude-code", "feed"):
        e = s[name]["environment"]
        assert e["JOBARR_CONFIG"] == e["JOBHUB_CONFIG"] == "/config/x.yml"
    e = s["jobarr"]["environment"]
    assert (e["JOBHUB_PASSWORD"], e["JOBARR_PASSWORD"]) == ("pw", "pw")
    assert (e["JOBHUB_SECRET"], e["JOBARR_SECRET"]) == ("sec", "sec")
    assert e["JOBHUB_EXTENSION_KEY"] == e["JOBARR_EXTENSION_KEY"] == "ek"
    assert e["JOBHUB_BIND"] == e["JOBARR_BIND"] == "0.0.0.0"
    assert s["claude-code"]["environment"]["JOBHUB_PRIVATE_WEBHOOK"] == "pw2"
    assert s["claude-code"]["environment"]["JOBARR_PRIVATE_WEBHOOK"] == "pw2"
    w = s["feed"]["environment"]
    assert w["JOBWATCH_WEBHOOK"] == w["JOBARR_FEED_WEBHOOK"] == "hook"


def test_every_service_mounts_the_plugin_folder_read_only():
    for name, svc in COMPOSE["services"].items():
        assert "${JOBARR_PLUGINS_SRC:-../data/adapters}:/adapters:ro" in svc["volumes"], name
    s = _services(TEXT, {"JOBARR_PLUGINS_SRC": "/p", "JOBHUB_ADAPTERS_SRC": "/not-this"})
    for name in ("jobarr", "claude-code", "feed"):
        assert "/p:/adapters:ro" in s[name]["volumes"], name


def test_new_names_win_over_old_ones():
    s = _services(TEXT, OLD_ENV | {"JOBARR_PUBLISH": "1.2.3.4:80", "JOBARR_DATA_DIR": "/nd",
                                   "JOBARR_FEED_WEBHOOK": "newhook", "JOBARR_PASSWORD": "newpw"})
    assert s["jobarr"]["ports"] == ["1.2.3.4:80:5050"]
    assert s["jobarr"]["volumes"][0] == "/nd:/data"
    assert s["feed"]["environment"]["JOBWATCH_WEBHOOK"] == "newhook"
    assert s["jobarr"]["environment"]["JOBHUB_PASSWORD"] == "newpw"


def test_defaults_are_unchanged_with_an_empty_env():
    s = _services(TEXT, {"JOBHUB_PASSWORD": "pw", "JOBHUB_SECRET": "sec"})
    assert s["jobarr"]["ports"] == ["127.0.0.1:5050:5050"]
    assert s["jobarr"]["volumes"][0] == "../data/data:/data"
    assert s["claude-code"]["volumes"][-2] == "../data/secrets:/secrets:ro"
    assert s["feed"]["environment"]["POLL_INTERVAL"] == 1800


def test_new_names_only_env_renders_the_whole_file():
    s = _services(TEXT, {"JOBARR_PASSWORD": "npw", "JOBARR_SECRET": "nsec"})
    e = s["jobarr"]["environment"]
    assert (e["JOBARR_PASSWORD"], e["JOBHUB_PASSWORD"]) == ("npw", "npw")
    assert (e["JOBARR_SECRET"], e["JOBHUB_SECRET"]) == ("nsec", "nsec")


def test_no_required_marker_inside_a_default():
    # Compose evaluates a default before it checks the outer variable, so a `:?`
    # nested in a `:-` fails even when the variable is set.
    for path, text in COMPOSE_FILES.items():
        for expr in _expressions(text, nested=True):
            m = re.match(r"\$\{[A-Z_]+:-(.*)\}$", expr, re.S)
            assert not (m and ":?" in m.group(1)), f"{path}: {expr}"
    assert _expressions("${A:-${B:-${C:?x}}}", nested=True) == [
        "${A:-${B:-${C:?x}}}", "${B:-${C:?x}}", "${C:?x}"]
    with pytest.raises(ValueError):
        _interp("${A:-${B:?x}}", {"A": "set"})


def _run_main(monkeypatch, capsys, env_vars, bind=None):
    from jobarr import __main__ as entry
    for name in ("JOBARR_PASSWORD", "JOBHUB_PASSWORD", "JOBARR_SECRET", "JOBHUB_SECRET",
                 "JOBARR_BIND", "JOBHUB_BIND"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env_vars.items():
        monkeypatch.setenv(name, value)
    if bind:
        monkeypatch.setenv("JOBARR_BIND", bind)
    started = []

    class FakeApp:
        def run(self, **kw):
            started.append(kw)

    monkeypatch.setattr(entry, "load_config", lambda: object())
    monkeypatch.setattr(entry, "create_app", lambda cfg: FakeApp())
    code = None
    try:
        entry.main()
    except SystemExit as exc:
        code = exc.code
    return code, started, capsys.readouterr().err


MISSING = "Jobarr listens on 0.0.0.0 but JOBARR_PASSWORD or JOBARR_SECRET is not set. Set both in the stack .env."


def test_open_bind_without_password_exits(monkeypatch, capsys):
    code, started, err = _run_main(monkeypatch, capsys, {"JOBARR_SECRET": "s"}, bind="0.0.0.0")
    assert code == 2 and not started and MISSING in err


def test_open_bind_without_secret_exits(monkeypatch, capsys):
    code, started, err = _run_main(monkeypatch, capsys, {"JOBARR_PASSWORD": "p"}, bind="0.0.0.0")
    assert code == 2 and not started and MISSING in err


def test_loopback_bind_needs_no_password(monkeypatch, capsys):
    for bind in ("127.0.0.1", "::1", "[::1]", "localhost", "127.0.0.2", "127.255.255.254"):
        code, started, err = _run_main(monkeypatch, capsys, {}, bind=bind)
        assert code is None and len(started) == 1 and err == ""


def test_other_binds_are_not_loopback(monkeypatch, capsys):
    for bind in ("0.0.0.0", "::", "10.0.0.5", "128.0.0.1", "127.0.0", "localhost.example.com"):
        code, started, err = _run_main(monkeypatch, capsys, {}, bind=bind)
        assert code == 2 and not started and MISSING.replace("0.0.0.0", bind) in err


def test_old_names_satisfy_the_start_check(monkeypatch, capsys):
    code, started, _ = _run_main(monkeypatch, capsys,
                                 {"JOBHUB_PASSWORD": "p", "JOBHUB_SECRET": "s"}, bind="0.0.0.0")
    assert code is None and len(started) == 1


def test_addon_compose_follows_the_same_fallback():
    for path, text in ADDON_COMPOSE.items():
        for svc in _services(text, {"JOBHUB_ADAPTERS_SRC": "/a"}).values():
            assert all(v.startswith("/a/") for v in svc["volumes"]), path
        for svc in _services(text, {}).values():
            assert all(v.startswith("../adapters/") for v in svc["volumes"]), path


def test_addon_compose_mounts_its_folder_inside_the_plugin_folder():
    # a nested mount in /adapters; JOBARR_ADAPTERS_SRC keeps its meaning and is not JOBARR_PLUGINS_SRC
    for path, text in ADDON_COMPOSE.items():
        s = _services(text, {"JOBARR_ADAPTERS_SRC": "/a", "JOBARR_PLUGINS_SRC": "/p"})
        for name in ("jobarr", "claude-code", "feed"):
            assert s[name]["volumes"], (path, name)
            assert all(v.startswith("/a/") and ":/adapters/" in v for v in s[name]["volumes"]), (path, name)


def test_wrapper_and_worker_agree_on_the_manual_lock_path():
    wrapper = (REPO_ROOT / "deploy/claude-wrapper.sh").read_text()
    assert "${JOBARR_MANUAL_LOCK:-${JOBHUB_MANUAL_LOCK:-/tmp/claude-manual.lock}}" in wrapper
    from jobarr import worker
    assert worker.DEFAULT_MANUAL_LOCK == "/tmp/claude-manual.lock"


def test_worker_image_picks_tectonic_by_arch():
    df = (REPO_ROOT / "deploy/Dockerfile.claude").read_text()
    assert "TARGETARCH" in df and "aarch64-unknown-linux-musl" in df and "x86_64-unknown-linux-musl" in df


def test_images_bake_the_workflow_folder():
    for f in ("Dockerfile.jobhub", "Dockerfile.claude"):
        assert "COPY workflow/ /workflow/" in (REPO_ROOT / "deploy" / f).read_text()


def test_dockerignore_keeps_data_and_git_out():
    lines = (REPO_ROOT / ".dockerignore").read_text().split()
    for entry in ("data", ".git", ".venv", "**/node_modules", "frontend/dist", "workflow/out", "workflow/jobs/inbox"):
        assert entry in lines


def test_worker_image_reuses_an_existing_group():
    df = (REPO_ROOT / "deploy/Dockerfile.claude").read_text()
    assert "getent group ${PGID}" in df
    logical = df.replace("\\\n", " ")
    for line in logical.splitlines():
        if "groupadd" in line:
            assert "|| groupadd" in line, line
    assert "-g ${PGID} -s /bin/bash claude" in logical


def test_dockerignore_keeps_local_databases_and_resumes_out():
    lines = (REPO_ROOT / ".dockerignore").read_text().split()
    for entry in ("feed/*.db*", "feed/*.egg-info", "workflow/resume/*", "!workflow/resume/template.tex"):
        assert entry in lines


def test_feed_runs_with_an_init_process():
    assert COMPOSE["services"]["feed"]["init"] is True


# ---- the package move (jobhub -> jobarr, feed/jobwatch -> jobarr.feed): static checks, no Docker
DEPLOY_FILES = ("Dockerfile.jobhub", "Dockerfile.jobwatch", "Dockerfile.claude", "compose.yaml")


def _deploy(name):
    return (REPO_ROOT / "deploy" / name).read_text()


def _logical_lines(text):
    return [ln.strip() for ln in text.replace("\\\n", " ").splitlines()]


def _copied_dirs(df):
    """Source folders a Dockerfile copies into the image (build stages excluded)."""
    out = []
    for ln in _logical_lines(df):
        if ln.startswith("COPY ") and "--from=" not in ln:
            out += [p.rstrip("/") for p in ln.split()[1:-1] if not p.startswith("-")]
    return out


def test_no_old_install_path_in_the_deploy_files():
    for name in DEPLOY_FILES:
        assert "/app/jobhub" not in _deploy(name), name


def test_jobhub_dist_is_the_frontends_copy_target():
    df = _deploy("Dockerfile.jobhub")
    target = re.search(r"COPY --from=frontend \S+ (\S+)", df).group(1)
    dist = re.search(r"JOBHUB_DIST=(\S+)", df).group(1)
    assert dist == target == "/app/jobarr/frontend/dist"
    assert re.search(r"JOBARR_DIST=(\S+)", df).group(1) == dist


def test_image_defaults_under_new_names_do_not_shadow_a_compose_old_name():
    # env.get reads JOBARR_ first, so an image default there would beat a JOBHUB_ value
    # that compose or the owner's .env sets.
    df = _deploy("Dockerfile.jobhub")
    env_block = df[df.index("ENV HOME"):df.index("EXPOSE")]
    new_names = re.findall(r"\b(JOBARR_[A-Z_]+)=", env_block)
    assert "JOBARR_DIST" in new_names
    compose_env = COMPOSE["services"]["jobarr"]["environment"]
    for name in new_names:
        assert "JOBHUB_" + name[len("JOBARR_"):] not in compose_env, name


def test_images_install_every_package_of_pyproject():
    import tomllib
    pkgs = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["packages"]
    top = {p.split(".")[0] for p in pkgs}
    assert top == {"jobarr", "jobhub", "jobwatch"}
    for name in ("Dockerfile.jobhub", "Dockerfile.jobwatch"):
        lines = _logical_lines(_deploy(name))
        install = next(i for i, ln in enumerate(lines) if "pip install" in ln and "-e /app/jobarr" in ln)
        copied = _copied_dirs("\n".join(lines[:install]))
        assert {"pyproject.toml", *top} <= set(copied), (name, copied)
        for ln in lines[:install]:
            if ln.startswith("COPY ") and any(t in ln.split()[1:2] or t + "/" in ln.split()[1:2] for t in top):
                assert ln.split()[-1].startswith("/app/jobarr/"), ln


def test_worker_image_has_no_pip_and_carries_every_name():
    df = _deploy("Dockerfile.claude")
    code = [ln for ln in _logical_lines(df) if not ln.startswith("#")]
    assert not any(w in ("pip", "pip3") for ln in code for w in re.split(r"[\s;&|]+", ln)), "the worker image has no pip"
    copies = [ln.split()[1:] for ln in _logical_lines(df) if ln.startswith("COPY ") and "--from=" not in ln]
    for pkg in ("jobarr", "jobhub", "jobwatch"):
        assert [pkg, f"/app/jobarr/{pkg}"] in copies, pkg  # the add-on imports jobarr.plugin_api
    assert ["config.yml", "/app/jobarr/config.yml"] in copies
    assert COMPOSE["services"]["claude-code"]["environment"]["PYTHONPATH"] == "/app/jobarr"
    assert COMPOSE["services"]["claude-code"]["command"] == ["python3", "-m", "jobarr.worker"]


def test_every_image_that_loads_plugins_carries_config_yml():
    # With JOBARR_CONFIG empty, load_config() reads /app/jobarr/config.yml. An image without
    # it loads the built-ins only and never an add-on's board.
    for name in ("Dockerfile.jobhub", "Dockerfile.jobwatch", "Dockerfile.claude"):
        copies = [ln.split()[1:] for ln in _logical_lines(_deploy(name))
                  if ln.startswith("COPY ") and "--from=" not in ln]
        assert any("config.yml" in srcs[:-1] and srcs[-1].startswith("/app/jobarr/")
                   for srcs in copies), name


def test_poll_loop_runs_the_feed_by_its_new_name():
    assert "python -m jobarr.feed" in (REPO_ROOT / "deploy/poll-loop.sh").read_text()


# ---- service and image names (Task 4)

def test_compose_service_and_image_names():
    svcs = COMPOSE["services"]
    assert set(svcs) == {"jobarr", "claude-code", "feed"}
    assert svcs["jobarr"]["image"] == "jobarr"
    assert svcs["claude-code"]["image"] == "jobarr-claude"
    assert svcs["feed"]["image"] == "jobarr-feed"


def test_deploy_commands_use_the_new_image_and_service_names():
    # Only the one-time note about the old names (prose) may name them.
    for name in ("DEPLOY.md", "QUICKSTART.md"):
        for line in _deploy(name).splitlines():
            if line.strip().startswith("docker tag"):
                assert not re.search(r"jobapps-|\bjobhub\b|\bjobwatch\b", line), (name, line)
    assert "docker tag jobarr jobarr:previous" in _deploy("DEPLOY.md")
    assert "docker tag jobarr-feed:previous jobarr-feed" in _deploy("DEPLOY.md")


def test_addon_compose_overrides_only_services_that_exist():
    # Add-on override files (adapters/*/compose.*.yml) are absent from a public checkout.
    if not ADDON_COMPOSE:
        pytest.skip("no add-on compose file present")
    for path, text in ADDON_COMPOSE.items():
        names = set(_services(text, {}))
        assert names <= set(COMPOSE["services"]), path
        assert {"jobarr", "claude-code"} <= names, path


def test_docs_say_remove_orphans_on_every_documented_up():
    files = [REPO_ROOT / "deploy" / "DEPLOY.md", REPO_ROOT / "deploy" / "QUICKSTART.md",
             REPO_ROOT / "README.md", REPO_ROOT / "scripts" / "setup.sh"]
    for path in files:
        for line in path.read_text().splitlines():
            if re.search(r"\bup\b", line) and ("COMPOSE" in line or "docker compose" in line):
                assert "--remove-orphans" in line, (path.name, line)
    note = ("The first `up` after this update must use `--remove-orphans`. Without it, the old "
            "`jobwatch` and `jobhub` containers keep running, the old `jobhub` container keeps "
            "port 5050, and the new stack cannot start.")
    assert note in " ".join(_deploy("DEPLOY.md").split())
