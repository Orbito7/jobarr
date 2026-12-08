import pytest

from jobarr.boards import AUTOPILOT_BOARDS, BOARD_LABELS, BOARDS, board_for


@pytest.mark.parametrize("url,want", [
    ("https://job-boards.greenhouse.io/acme/jobs/1", "greenhouse"),
    ("https://boards.greenhouse.io/acme/jobs/1", "greenhouse"),
    ("https://job-boards.eu.greenhouse.io/acme/jobs/1", "greenhouse"),
    ("https://jobs.lever.co/acme/abc", "lever"),
    ("https://jobs.eu.lever.co/acme/abc", "lever"),
    ("https://JOBS.ASHBYHQ.COM/acme/abc", "ashby"),
    ("https://acme.wd5.myworkdayjobs.com/en-US/x/job/1", "workday"),
    ("https://myworkdayjobs.com/x", "workday"),
    ("https://example.com/jobs/1", "other"),
    ("https://evil-myworkdayjobs.com/x", "other"),
    ("https://greenhouse.io.evil.com/x", "other"),
    ("not a url", "other"),
    ("http://[bad", "other"),
    ("", "other"),
    (None, "other"),
])
def test_board_for_url(url, want):
    assert board_for("simplify", url) == want


@pytest.mark.parametrize("ats", ["greenhouse", "lever", "ashby", "workday"])
def test_board_for_ats_passthrough(ats):
    assert board_for(ats, "https://example.com/x") == ats
    assert board_for(ats, None) == ats


def test_unknown_ats_without_url_is_other():
    assert board_for("demo", None) == "other"


def test_constants():
    assert set(BOARD_LABELS) == set(BOARDS)
    assert set(AUTOPILOT_BOARDS) <= set(BOARDS)
