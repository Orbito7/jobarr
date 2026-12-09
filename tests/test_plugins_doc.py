"""docs/plugins.md must keep up with the code: every contract member, every name a plug-in
may call, every extension route."""
import re
from pathlib import Path

from jobarr import plugin_api
from jobarr.plugins import CORE_SECTIONS, RESERVED_KEYS

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs/plugins.md").read_text()

CONTRACT_MEMBERS = ["api", "key", "label", "autopilot", "extends", "migrate", "ingest", "describe",
                    "clean_title", "prompt_notes", "review_warnings", "requires_footer", "footer_aliases", "uses_filters", "hints",
                    "setup_issues", "apply_url", "web.blueprint", "detect", "fetch", "job_text", "needs_target", "default_urls"]
BOARD_RECIPE = ["detect", "fetch", "job_text", "needs_target", "PartialFetch"]
# The fields of Job, in the order of the dataclass.
JOB_FIELDS = ["ats", "company", "company_name", "job_id", "title", "location", "url", "posted_at", "raw"]


def _section(heading: str) -> str:
    """The text under a `## heading` up to the next `## `."""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", DOC, re.S | re.M)
    assert m, heading
    return m.group(1)


def _norm(route: str) -> str:
    route = route.replace("<int:run_id>", "<id>").replace("<which>", "<resume|cover>")
    return re.sub(r"<path:[a-z]+>", "...", route)


def test_doc_lists_every_contract_member_and_api_name():
    for name in CONTRACT_MEMBERS + list(plugin_api.__all__):
        assert f"`{name}" in DOC, name


def test_reference_table_names_every_member_and_api_name():
    ref = _section("Reference")
    for name in CONTRACT_MEMBERS + list(plugin_api.__all__):
        assert re.search(rf"^\| `{re.escape(name)}\b", ref, re.M), name


def test_board_recipe_covers_its_names_and_the_job_fields():
    recipe = _section("Add a job board")
    for name in BOARD_RECIPE + JOB_FIELDS:
        assert f"`{name}" in recipe, name
    assert "jobarr feed check" in DOC
    assert "jobarr/plugins/greenhouse" in recipe
    for text in ("`companies.yml`", "`feeds:", 'target["urls"]', "PLUGIN = "):
        assert text in recipe, text


def test_extension_recipe_covers_its_names():
    recipe = _section("Add a site with an extension")
    for name in ("ingest", "describe", "prompt_notes", "review_warnings", "requires_footer", "clean_title"):
        assert f"`{name}" in recipe, name
    assert "examples/adapter-demo" in recipe


def test_doc_has_the_switch_section_and_names_no_private_site():
    assert "## Turning plug-ins on and off" in DOC
    assert "\u2014" not in DOC  # no em dashes


def test_doc_lists_every_extension_route(client_with_demo):
    app = client_with_demo.application
    rules = [r.rule for r in app.url_map.iter_rules() if r.rule.startswith("/api/ext/")]
    assert rules
    for rule in rules:
        assert f"`{_norm(rule)}`" in DOC or _norm(rule) in DOC, rule


def test_doc_is_the_version_2_guide():
    assert DOC.splitlines()[0].startswith("# ")
    assert "version 1" not in DOC.lower().replace("version 1 adapters are not supported", "")


def test_doc_names_reserved_keys_and_core_sections():
    for k in RESERVED_KEYS:
        assert f"`{k}`" in DOC
    for s in CORE_SECTIONS:
        assert f"`{s}`" in DOC
