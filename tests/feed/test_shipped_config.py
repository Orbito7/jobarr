"""The shipped example configs load through the real loaders."""

from pathlib import Path

import pytest

from jobarr.feed.config import load_companies
from jobarr.feed.filters import load_filters

ROOT = Path(__file__).resolve().parents[2]
DIRS = [ROOT / "feed" / "config", ROOT / "deploy" / "examples"]


@pytest.mark.parametrize("d", DIRS, ids=lambda d: d.parent.name + "/" + d.name)
def test_shipped_config_loads(d):
    reg = load_companies(d / "companies.yml")
    assert {c.ats for c in reg.companies} == {"greenhouse", "lever", "ashby", "workday"}
    assert len(reg.companies) == 5
    f = load_filters(d / "filters.yml")
    assert f.include_title == ["intern", "new grad"]


def test_feed_config_matches_deploy_examples():
    for name in ("companies.yml", "filters.yml"):
        assert (DIRS[0] / name).read_text() == (DIRS[1] / name).read_text()
