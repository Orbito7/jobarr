"""/api/profile: the Profile and its footer image."""

from __future__ import annotations

import pytest

from jobarr import profile, runs, settings
from .test_profile import JORDAN

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes"


@pytest.fixture
def client(app):
    return app.test_client()


def refresh_flag(cfg):
    c = runs.connect(cfg.runs.runs_db)
    try:
        return settings.get_value(c, "resume.refresh")
    finally:
        c.close()


def test_get_before_any_save(client):
    d = client.get("/api/profile").get_json()
    assert d == {"ok": True, "profile": None, "complete": False, "footer_image": False}


def test_put_then_get_round_trips(client, cfg):
    r = client.put("/api/profile", json=JORDAN)
    assert r.status_code == 200
    d = r.get_json()
    assert d["previous"] is None and d["complete"] and d["profile"]["short_name"] == "Jordan"
    assert client.get("/api/profile").get_json()["profile"] == d["profile"]
    assert refresh_flag(cfg) == "1"
    d2 = client.put("/api/profile", json={**JORDAN, "phone": ""}).get_json()
    assert d2["previous"]["phone"] == "555-010-0199"


def test_bad_field_gives_400_with_field(client, cfg):
    r = client.put("/api/profile", json={**JORDAN, "links": ["javascript:alert(1)"]})
    assert r.status_code == 400
    d = r.get_json()
    assert d["ok"] is False and d["field"] == "links" and d["error"]
    assert refresh_flag(cfg) is None


def test_bad_email_characters_give_400(client):
    r = client.put("/api/profile", json={**JORDAN, "email": "a}b@example.com"})
    assert r.status_code == 400 and r.get_json()["field"] == "email"


def test_non_object_body_gives_400(client):
    assert client.put("/api/profile", json=[1]).status_code == 400


def test_footer_rejects_non_png(client, cfg):
    r = client.put("/api/profile/footer", data=b"GIF89a....")
    assert r.status_code == 400 and r.get_json()["error"] == "Upload a PNG under 1 MB."
    assert not profile.footer_path(cfg).exists()


def test_footer_rejects_big_png(client):
    assert client.put("/api/profile/footer", data=PNG + b"x" * 1_000_000).status_code == 400


def test_footer_put_twice_keeps_previous(client, cfg):
    assert client.put("/api/profile/footer", data=PNG).get_json()["footer_image"] is True
    newer = PNG + b"2"
    client.put("/api/profile/footer", data=newer)
    path = profile.footer_path(cfg)
    assert path.read_bytes() == newer
    assert path.with_name("footer.prev.png").read_bytes() == PNG
    assert client.get("/api/profile/footer").data == newer
    assert refresh_flag(cfg) == "1"


def test_footer_replace_never_leaves_a_moment_without_the_image(client, cfg, monkeypatch):
    import os
    from jobarr import api_profile
    client.put("/api/profile/footer", data=PNG)
    path = profile.footer_path(cfg)
    gaps = []
    real = os.replace

    def watching(src, dst, *a, **k):
        gaps.append(not path.exists())  # footer.png must exist right before every move
        real(src, dst, *a, **k)
        gaps.append(not path.exists())  # and right after it
        return None

    monkeypatch.setattr(api_profile.os, "replace", watching)
    newer = PNG + b"-newer"
    client.put("/api/profile/footer", data=newer)
    assert gaps and not any(gaps)
    assert path.read_bytes() == newer
    assert path.with_name("footer.prev.png").read_bytes() == PNG
    assert sorted(p.name for p in path.parent.iterdir()) == ["footer.png", "footer.prev.png"]


def test_footer_delete_moves_it_aside(client, cfg):
    client.put("/api/profile/footer", data=PNG)
    assert client.delete("/api/profile/footer").get_json()["footer_image"] is False
    assert client.get("/api/profile/footer").status_code == 404
    assert profile.footer_path(cfg).with_name("footer.prev.png").read_bytes() == PNG


def test_delete_with_no_footer_is_fine(client):
    assert client.delete("/api/profile/footer").status_code == 200


def test_restore_after_delete(client, cfg):
    client.put("/api/profile/footer", data=PNG)
    client.delete("/api/profile/footer")
    d = client.post("/api/profile/footer/restore").get_json()
    assert d["footer_image"] is True and client.get("/api/profile/footer").data == PNG


def test_restore_after_replace_trades_the_bytes(client, cfg):
    newer = PNG + b"-newer"
    client.put("/api/profile/footer", data=PNG)
    client.put("/api/profile/footer", data=newer)
    assert client.post("/api/profile/footer/restore").status_code == 200
    assert client.get("/api/profile/footer").data == PNG
    assert profile.footer_path(cfg).with_name("footer.prev.png").read_bytes() == newer
    # pressing Undo is itself undoable by the same call
    client.post("/api/profile/footer/restore")
    assert client.get("/api/profile/footer").data == newer
    assert not profile.footer_path(cfg).with_name("footer.swap.png").exists()


def test_restore_with_nothing_to_restore_is_404(client):
    r = client.post("/api/profile/footer/restore")
    assert r.status_code == 404 and r.get_json()["error"] == "Nothing to restore."
    client.put("/api/profile/footer", data=PNG)  # a first upload has no previous file either
    assert client.post("/api/profile/footer/restore").status_code == 404


def test_restore_sets_the_refresh_key(client, cfg):
    client.put("/api/profile/footer", data=PNG)
    client.delete("/api/profile/footer")
    c = runs.connect(cfg.runs.runs_db)
    try:
        settings.set_value(c, "resume.refresh", None)
    finally:
        c.close()
    client.post("/api/profile/footer/restore")
    assert refresh_flag(cfg) == "1"


@pytest.mark.parametrize("method,path", [("get", "/api/profile"), ("put", "/api/profile"),
                                         ("get", "/api/profile/footer"), ("put", "/api/profile/footer"),
                                         ("delete", "/api/profile/footer"),
                                         ("post", "/api/profile/footer/restore")])
def test_every_route_needs_the_login(authed_app, method, path):
    assert getattr(authed_app.test_client(), method)(path).status_code == 401


def test_logged_in_can_read(logged_in):
    assert logged_in.get("/api/profile").status_code == 200


def test_put_formats_a_north_american_phone(client):
    d = client.put("/api/profile", json={**JORDAN, "phone": "+15550100199"}).get_json()
    assert d["profile"]["phone"] == "555-010-0199"
