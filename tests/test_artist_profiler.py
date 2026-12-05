from unittest.mock import MagicMock, patch
import pytest

import artist_profiler as ap
import db_store as db


@pytest.fixture(autouse=True)
def clear_cache():
    db.invalidate_dashboard_cache()
    yield
    db.invalidate_dashboard_cache()


def test_detect_language_scene():
    assert ap.detect_language_scene(["Arijit Singh", "Tum Hi Ho", "Bollywood"]) == "Hindi / Bollywood"
    assert ap.detect_language_scene(["YOASOBI", "アイドル", "J-Pop"]) == "Japanese / J-Pop"
    assert ap.detect_language_scene(["BTS", "방탄소년단", "K-Pop"]) == "Korean / K-Pop"
    assert ap.detect_language_scene(["Bad Bunny", "Reggaeton"]) == "Latin / Spanish"
    assert ap.detect_language_scene(["Ed Sheeran", "Shape of You"]) == "Global / English"


def test_profile_artist_merges_deezer_and_itunes_and_caches():
    deezer_search_resp = MagicMock(status_code=200)
    deezer_search_resp.json.return_value = {
        "data": [{"id": 999, "name": "Yoasobi", "picture_medium": "https://img/yoasobi.jpg"}]
    }
    deezer_top_resp = MagicMock(status_code=200)
    deezer_top_resp.json.return_value = {
        "data": [{"title": "Idol", "bpm": 166}, {"title": "Yoru ni Kakeru", "bpm": 130}]
    }
    deezer_rel_resp = MagicMock(status_code=200)
    deezer_rel_resp.json.return_value = {
        "data": [{"name": "Ado"}, {"name": "Yorushika"}]
    }
    itunes_resp = MagicMock(status_code=200)
    itunes_resp.json.return_value = {
        "results": [{"primaryGenreName": "J-Pop", "trackName": "Idol", "artworkUrl100": "https://it/1.jpg"}]
    }

    def fake_get(url, **kwargs):
        if "deezer.com/search/artist" in url:
            return deezer_search_resp
        if "/top" in url:
            return deezer_top_resp
        if "/related" in url:
            return deezer_rel_resp
        if "itunes.apple.com" in url:
            return itunes_resp
        raise AssertionError(f"Unexpected URL: {url}")

    with patch("artist_profiler.requests.get", side_effect=fake_get):
        prof = ap.profile_artist("Yoasobi", force_refresh=True)

    assert prof["name"] == "Yoasobi"
    assert prof["image_url"] == "https://img/yoasobi.jpg"
    assert prof["bpm"] == 148.0
    assert "J-Pop" in prof["genres"]
    assert prof["language"] == "Japanese / J-Pop"
    assert prof["related_artists"] == ["Ado", "Yorushika"]
    assert prof["source"] == "deezer"

    # Second call must hit SQLite cache without network
    with patch("artist_profiler.requests.get", side_effect=AssertionError("Should hit cache")):
        cached = ap.profile_artist("Yoasobi")
        assert cached["bpm"] == 148.0


def test_offline_network_failure_degrades_gracefully():
    with patch("artist_profiler.requests.get", side_effect=RuntimeError("Offline")):
        prof = ap.profile_artist("Arijit Singh", force_refresh=True)
        assert prof["name"] == "Arijit Singh"
        assert prof["source"] == "curated"
        assert prof["bpm"] == 86.0

        batch = ap.profile_artists_batch(["Unknown Indie Singer", "Anuv Jain"])
        assert len(batch) == 2
        assert batch["Unknown Indie Singer"]["source"] == "heuristic"


def test_live_artist_search_endpoint():
    deezer_resp = MagicMock(status_code=200)
    deezer_resp.json.return_value = {
        "data": [{"name": "Tame Impala", "picture_medium": "https://img/tame.jpg"}]
    }
    from web_app import app
    client = app.test_client()

    with patch("artist_profiler.requests.get", return_value=deezer_resp):
        res = client.get("/api/onboarding/artist-search?q=Tame%20Impala")
        assert res.status_code == 200
        payload = res.get_json()
        assert payload["status"] == "success"
        assert payload["artists"][0]["name"] == "Tame Impala"
        assert payload["artists"][0]["image_url"] == "https://img/tame.jpg"
