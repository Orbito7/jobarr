"""JD extraction from each ATS's raw JSON (reuse jobwatch fixtures)."""

import json

import pytest

from jobarr import jd
from jobarr.jd import extract_jd, PLACEHOLDER
from tests.conftest import JOBWATCH_FIXTURES

pytestmark = pytest.mark.skipif(
    not JOBWATCH_FIXTURES.exists(), reason="jobwatch fixtures not found"
)


@pytest.fixture(autouse=True)
def _loaded(builtins):
    return builtins


def _row(ats, item, company="acme", job_id="1"):
    return {"ats": ats, "company": company, "job_id": job_id, "raw": json.dumps(item)}


def _load(name):
    return json.loads((JOBWATCH_FIXTURES / name).read_text())


def test_greenhouse_content_unescaped_and_stripped(cfg):
    item = _load("greenhouse_stripe.json")["jobs"][0]
    ex = extract_jd(_row("greenhouse", item), cfg)
    assert not ex.needs_paste
    # HTML entities/tags gone.
    assert "<" not in ex.text and "&lt;" not in ex.text
    assert len(ex.text) > 100


def test_lever_uses_description_plain(cfg):
    data = _load("lever_palantir.json")
    item = data[0] if isinstance(data, list) else data["jobs"][0]
    ex = extract_jd(_row("lever", item), cfg)
    assert not ex.needs_paste
    assert ex.text == item["descriptionPlain"].strip()


def test_ashby_uses_description_plain(cfg):
    item = _load("ashby_ramp.json")["jobs"][0]
    ex = extract_jd(_row("ashby", item), cfg)
    assert not ex.needs_paste
    assert "<" not in ex.text
    assert ex.text.startswith(item["descriptionPlain"].strip()[:20])


def test_simplify_has_no_jd_placeholder(cfg):
    data = _load("simplify_listings.json")
    item = (data if isinstance(data, list) else data["jobs"])[0]
    ex = extract_jd(_row("simplify", item), cfg)
    assert ex.needs_paste
    assert ex.text == PLACEHOLDER


def test_missing_raw_is_placeholder(cfg):
    ex = extract_jd({"ats": "greenhouse", "company": "x", "job_id": "1", "raw": "{}"}, cfg)
    assert ex.needs_paste


def test_has_description_by_ats(cfg):
    assert jd.has_description(_row("greenhouse", {"content": "<p>Build</p>"})) is True
    assert jd.has_description(_row("simplify", {})) is False
    assert jd.has_description(_row("workday", {"externalPath": "/x"})) is None
    assert jd.has_description(_row("simplify", {jd.PASTED_KEY: "Pasted"})) is True


def test_extract_prefers_pasted_text(cfg):
    out = jd.extract_jd(_row("simplify", {jd.PASTED_KEY: "Pasted JD"}), cfg)
    assert out.text == "Pasted JD" and out.needs_paste is False


def test_adapter_row_uses_stored_description(cfg):
    """A job an adapter brought in keeps its own data under raw[<its key>]: its stored
    description is used as it is (no HTML unescaping), with or without the adapter loaded."""
    row = _row("demo", {"description": "  The full posting &amp; <b>more</b>  ", "demo": {}},
               company="acme", job_id="100001")
    assert jd.has_description(row) is True
    ex = extract_jd(row, cfg)
    assert not ex.needs_paste and ex.text == "The full posting &amp; <b>more</b>"


def test_old_adapter_row_uses_stored_description(cfg):
    # an adapter-ingested shape (raw[<source>] is a dict), stored before any adapter loaded
    row = _row("portal", {"description": "  The full posting  ", "portal": {"row": {}}})
    assert extract_jd(row, cfg).text == "The full posting"
