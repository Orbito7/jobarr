"""The document-name prefix core uses: the Profile's short name (an adapter may override
it with its own `doc_prefix` setting; see test_api_extension.py)."""

from jobarr import profile, runs


def _conn(cfg):
    return runs.connect(cfg.runs.runs_db)


def test_prefix_is_the_profile_short_name(cfg, with_profile):
    c = _conn(cfg)
    try:
        assert profile.doc_prefix(c) == "Jordan"
    finally:
        c.close()


def test_no_profile_is_empty_not_an_error(cfg):
    c = _conn(cfg)
    try:
        assert profile.doc_prefix(c) == ""
    finally:
        c.close()
