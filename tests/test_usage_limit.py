"""Spotting the Claude usage-limit message and its reset time."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from jobarr import usage_limit

PACIFIC = ZoneInfo("America/Los_Angeles")


def test_detect_pipe_epoch():
    now = datetime(2026, 11, 12, 20, 0, tzinfo=timezone.utc)
    at = int((now + timedelta(hours=2)).timestamp())
    got = usage_limit.detect(f"Claude AI usage limit reached|{at}", now)
    assert got == now + timedelta(hours=2)


def test_detect_resets_wall_time_with_zone():
    now = datetime(2026, 11, 12, 13, 0, tzinfo=PACIFIC).astimezone(timezone.utc)
    got = usage_limit.detect("5-hour limit reached ∙ resets 3pm (America/Los_Angeles)", now)
    assert got == datetime(2026, 11, 12, 15, 0, tzinfo=PACIFIC).astimezone(timezone.utc)


def test_detect_resets_with_minutes():
    now = datetime(2026, 11, 12, 13, 0, tzinfo=PACIFIC).astimezone(timezone.utc)
    got = usage_limit.detect("You've hit your limit · resets 3:30pm (America/Los_Angeles)", now)
    assert got == datetime(2026, 11, 12, 15, 30, tzinfo=PACIFIC).astimezone(timezone.utc)


def test_detect_resets_past_time_rolls_to_tomorrow():
    now = datetime(2026, 11, 12, 16, 0, tzinfo=PACIFIC).astimezone(timezone.utc)
    got = usage_limit.detect("You've hit your limit · resets 3pm (America/Los_Angeles)", now)
    assert got == datetime(2026, 11, 13, 15, 0, tzinfo=PACIFIC).astimezone(timezone.utc)


def test_detect_resets_am():
    now = datetime(2026, 11, 12, 23, 0, tzinfo=PACIFIC).astimezone(timezone.utc)
    got = usage_limit.detect("Usage limit reached. Resets 2am (America/Los_Angeles)", now)
    assert got == datetime(2026, 11, 13, 2, 0, tzinfo=PACIFIC).astimezone(timezone.utc)


def test_detect_no_time_30_min():
    now = datetime(2026, 11, 12, 20, 0, tzinfo=timezone.utc)
    assert usage_limit.detect("Claude AI usage limit reached", now) == now + timedelta(minutes=30)


def test_detect_unknown_zone_uses_local():
    now = datetime(2026, 11, 12, 20, 0, tzinfo=timezone.utc)
    got = usage_limit.detect("You've hit your limit · resets 3pm (Nowhere/Land)", now)
    assert got is not None and now < got <= now + timedelta(days=1)


def test_detect_other_errors_none():
    now = datetime(2026, 11, 12, 20, 0, tzinfo=timezone.utc)
    for text in ("claude exited 1: auth failed", "Invalid API key · Please run /login", "",
                 "rate limit of the test API reached"):
        assert usage_limit.detect(text, now) is None
