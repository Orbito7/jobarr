from jobarr import env


def _clear(monkeypatch, *names):
    for n in names:
        monkeypatch.delenv(n, raising=False)


def test_new_name_wins(monkeypatch):
    monkeypatch.setenv("JOBARR_PORT", "6000")
    monkeypatch.setenv("JOBHUB_PORT", "5050")
    assert env.get("PORT") == "6000"


def test_old_name_is_the_fallback(monkeypatch):
    monkeypatch.delenv("JOBARR_PORT", raising=False)
    monkeypatch.setenv("JOBHUB_PORT", "5050")
    assert env.get("PORT") == "5050"


def test_legacy_feed_webhook(monkeypatch):
    _clear(monkeypatch, "JOBARR_FEED_WEBHOOK", "JOBHUB_FEED_WEBHOOK")
    monkeypatch.setenv("JOBWATCH_WEBHOOK", "https://example.invalid/x")
    assert env.get("FEED_WEBHOOK") == "https://example.invalid/x"


def test_new_feed_webhook_beats_legacy(monkeypatch):
    monkeypatch.setenv("JOBARR_FEED_WEBHOOK", "https://example.invalid/new")
    monkeypatch.setenv("JOBWATCH_WEBHOOK", "https://example.invalid/old")
    assert env.get("FEED_WEBHOOK") == "https://example.invalid/new"


def test_empty_new_name_falls_back(monkeypatch):
    monkeypatch.setenv("JOBARR_PORT", "")
    monkeypatch.setenv("JOBHUB_PORT", "5050")
    assert env.get("PORT") == "5050"


def test_default_when_nothing_is_set(monkeypatch):
    _clear(monkeypatch, "JOBARR_PORT", "JOBHUB_PORT")
    assert env.get("PORT") is None
    assert env.get("PORT", "5050") == "5050"
