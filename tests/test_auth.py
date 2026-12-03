import pytest
from unittest.mock import patch
import auth_service as auth


def test_auth_not_required_by_default(monkeypatch):
    monkeypatch.delenv("LINUS_PASSCODE", raising=False)
    with patch("auth_service.db.get_app_state", return_value=""):
        assert auth.is_auth_required() is False
        assert auth.verify_passcode("anything") is True
        assert auth.validate_session_token("any_token") is True


def test_auth_required_with_env(monkeypatch):
    monkeypatch.setenv("LINUS_PASSCODE", "4321")
    assert auth.is_auth_required() is True
    assert auth.verify_passcode("4321") is True
    assert auth.verify_passcode("wrong") is False


def test_token_generation_and_validation(monkeypatch):
    monkeypatch.setenv("LINUS_PASSCODE", "9999")
    token = auth.generate_session_token()
    assert token is not None
    assert ":" in token
    assert auth.validate_session_token(token) is True
    assert auth.validate_session_token("invalid:token") is False


def test_pbkdf2_passcode_storage_and_invalidation(monkeypatch):
    monkeypatch.delenv("LINUS_PASSCODE", raising=False)
    monkeypatch.setenv("LINUS_SECRET_KEY", "unit-test-secret-key-xyz")
    assert auth.set_passcode("5678") == (True, "Passcode updated successfully.")

    import db_store as db
    stored = db.get_app_state("linus_passcode", "")
    assert stored.startswith("pbkdf2_sha256$")
    assert "5678" not in stored
    assert auth.verify_passcode("5678") is True
    assert auth.verify_passcode("0000") is False

    token_old = auth.generate_session_token()
    assert auth.validate_session_token(token_old) is True

    # Changing PIN must invalidate previously issued tokens
    ok, _ = auth.set_passcode("9999", old_passcode="5678")
    assert ok is True
    assert auth.validate_session_token(token_old) is False

    # Clear PIN cleanly
    assert auth.set_passcode("", old_passcode="9999")[0] is True


def test_expired_and_future_tokens_rejected(monkeypatch):
    monkeypatch.setenv("LINUS_PASSCODE", "1234")
    monkeypatch.setenv("LINUS_SECRET_KEY", "unit-test-secret-key-xyz")
    token = auth.generate_session_token()
    ts_str, sig = token.split(":", 1)
    assert auth.validate_session_token(f"{int(ts_str) - 40 * 86400}:{sig}") is False
    assert auth.validate_session_token(f"{int(ts_str) + 3600}:{sig}") is False


def test_webapp_global_auth_enforcement(monkeypatch):
    monkeypatch.setenv("LINUS_PASSCODE", "2468")
    monkeypatch.setenv("LINUS_SECRET_KEY", "unit-test-secret-key-xyz")
    import web_app
    web_app._AUTH_FAILURES.clear()
    client = web_app.app.test_client()

    # Public routes stay accessible
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/auth/status").status_code == 200

    # Protected API & media routes reject unauthenticated callers
    assert client.get("/api/library").status_code == 401
    assert client.post("/api/state", json={"favorites": []}).status_code == 401
    assert client.get("/media/deadbeef").status_code == 401

    # Login sets HttpOnly cookie and grants access
    login_resp = client.post("/api/auth/login", json={"pin": "2468"})
    assert login_resp.status_code == 200
    set_cookie = login_resp.headers.get("Set-Cookie", "")
    assert "HttpOnly" in set_cookie

    assert client.get("/api/library").status_code == 200
    token = login_resp.get_json()["token"]
    assert client.get("/api/settings", headers={"X-Linus-Token": token}).status_code == 200
