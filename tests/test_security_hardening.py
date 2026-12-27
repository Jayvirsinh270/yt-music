"""Regression tests for Phase 1 security, API validation, and header hardening."""

from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

import web_app
from web_app import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_security_headers_present_and_health_version_synced(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.get_json()["version"] == web_app.APP_VERSION
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert res.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert "Permissions-Policy" in res.headers


def test_api_404_returns_json(client):
    res = client.get("/api/does-not-exist-xyz")
    assert res.status_code == 404
    data = res.get_json()
    assert data is not None
    assert data["status"] == "error"
    assert data["code"] == 404


def test_download_rejects_domain_suffix_bypass(client):
    for bad_url in (
        "https://evilyoutube.com/watch?v=dQw4w9WgXcQ",
        "https://not-youtu.be/dQw4w9WgXcQ",
        "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
        "https://fakebandcamp.com/track/test",
    ):
        res = client.post("/api/download", json={"url": bad_url})
        assert res.status_code == 400, f"Expected 400 for {bad_url}, got {res.status_code}"


def test_wallpaper_fetch_rejects_non_image_content_type(client):
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
    fake_resp.iter_content.return_value = [b"<script>alert(1)</script>"]

    with patch("web_app.req.get", return_value=fake_resp), patch(
        "web_app._is_safe_external_url", return_value=(True, "")
    ):
        res = client.get("/api/wallpaper/fetch-url?url=https://example.com/evil.html")
        assert res.status_code == 415


def test_wallpaper_fetch_rejects_svg(client):
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.headers = {"Content-Type": "image/svg+xml"}
    fake_resp.iter_content.return_value = [b"<svg onload=alert(1)></svg>"]

    with patch("web_app.req.get", return_value=fake_resp), patch(
        "web_app._is_safe_external_url", return_value=(True, "")
    ):
        res = client.get("/api/wallpaper/fetch-url?url=https://example.com/evil.svg")
        assert res.status_code == 415


def test_wallpaper_upload_rejects_mismatched_magic_bytes(client):
    data = {"wallpaper": (BytesIO(b"<html>not an image</html>"), "fake.jpg")}
    res = client.post("/api/wallpaper/upload", data=data, content_type="multipart/form-data")
    assert res.status_code == 400
    assert "do not match" in res.get_json()["error"].lower()


def test_safe_numeric_query_params_do_not_500(client):
    res = client.get("/api/search?q=test&limit=not-a-number")
    assert res.status_code == 200

    with patch("podcast_service.save_episode_position", return_value=True):
        res = client.post("/api/podcast/episode/position", json={"episode_id": "ep1", "position": "bad"})
        assert res.status_code == 200


def test_initial_pin_setup_blocked_from_non_loopback(client, monkeypatch):
    monkeypatch.delenv("LINUS_PASSCODE", raising=False)
    monkeypatch.delenv("LINUS_SETUP_TOKEN", raising=False)
    with patch("auth_service.db.get_app_state", return_value=""):
        res = client.post(
            "/api/auth/set-pin",
            json={"new_pin": "1234"},
            environ_overrides={"REMOTE_ADDR": "192.168.1.55"},
        )
        assert res.status_code == 403


def test_initial_pin_setup_allowed_with_setup_token(client, monkeypatch):
    monkeypatch.delenv("LINUS_PASSCODE", raising=False)
    monkeypatch.setenv("LINUS_SETUP_TOKEN", "boot-secret-token")
    with patch("auth_service.db.get_app_state", return_value=""), patch(
        "auth_service.set_passcode", return_value=(True, "Passcode updated successfully.")
    ):
        res = client.post(
            "/api/auth/set-pin",
            json={"new_pin": "1234"},
            headers={"X-Linus-Setup-Token": "boot-secret-token"},
            environ_overrides={"REMOTE_ADDR": "192.168.1.55"},
        )
        assert res.status_code == 200


def test_podcast_rejects_doctype_beyond_first_8kb():
    import podcast_service

    padded_xml = b" " * 9000 + b"<!DOCTYPE foo []><rss><channel></channel></rss>"
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.headers = {}
    fake_resp.iter_content.return_value = [padded_xml]
    fake_resp.raise_for_status.return_value = None

    with (
        patch("podcast_service._validate_feed_url"),
        patch("podcast_service.requests.get", return_value=fake_resp),
        pytest.raises(ValueError, match="DOCTYPE"),
    ):
        podcast_service.parse_feed("https://example.com/feed.xml")
