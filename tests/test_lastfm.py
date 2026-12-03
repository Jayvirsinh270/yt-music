import pytest
from lastfm_service import _build_signature, get_status


def test_build_signature():
    params = {"method": "track.scrobble", "track": "Song", "artist": "Artist"}
    secret = "secret123"
    sig = _build_signature(params, secret)
    assert isinstance(sig, str)
    assert len(sig) == 32  # md5 hex length


def test_lastfm_status_unconfigured(monkeypatch):
    monkeypatch.delenv("LASTFM_API_KEY", raising=False)
    monkeypatch.delenv("LASTFM_API_SECRET", raising=False)
    status = get_status()
    assert "configured" in status
    assert status["configured"] is False


def test_get_session_includes_api_sig(monkeypatch):
    from unittest.mock import MagicMock, patch
    import lastfm_service as lfm

    monkeypatch.setenv("LASTFM_API_KEY", "test_key")
    monkeypatch.setenv("LASTFM_API_SECRET", "test_secret")

    mock_resp = MagicMock()
    mock_resp.json.return_value = {"session": {"key": "sk_123", "name": "alice"}}

    with patch("lastfm_service.requests.get", return_value=mock_resp) as mock_get:
        res = lfm.get_session("tok_abc")
        assert res["session_key"] == "sk_123"
        assert res["username"] == "alice"
        sent_params = mock_get.call_args.kwargs["params"]
        assert "api_sig" in sent_params
        assert len(sent_params["api_sig"]) == 32
