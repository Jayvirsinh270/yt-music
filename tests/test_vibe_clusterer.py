from unittest.mock import patch
import pytest

import db_store as db
import frequency_matcher as fm
import recommendation_engine as rec
import taste_seeds_service as taste_seeds
import vibe_clusterer as vc


@pytest.fixture(autouse=True)
def reset_cache():
    taste_seeds.clear_taste_seeds()
    db.invalidate_dashboard_cache()
    yield
    taste_seeds.clear_taste_seeds()
    db.invalidate_dashboard_cache()


def test_cluster_keeps_similar_artists_together():
    profiles = {
        "Anuv Jain": {"vibe": [-0.25, -0.60], "bpm": 76.0, "genres": ["Indie", "Acoustic"], "language": "Hindi / Bollywood", "related_artists": ["Prateek Kuhad"]},
        "Prateek Kuhad": {"vibe": [-0.20, -0.55], "bpm": 78.0, "genres": ["Indie", "Folk"], "language": "Hindi / Bollywood", "related_artists": ["When Chai Met Toast"]},
    }
    clusters = vc.cluster_artist_profiles(profiles, max_clusters=3)
    assert len(clusters) == 1
    assert set(clusters[0]["artists"]) == {"Anuv Jain", "Prateek Kuhad"}


def test_cluster_separates_opposite_vibes():
    profiles = {
        "Anuv Jain": {"vibe": [-0.25, -0.60], "bpm": 76.0, "genres": ["Indie", "Acoustic"], "language": "Hindi / Bollywood", "related_artists": ["Abdul Hannan"]},
        "Arijit Singh": {"vibe": [-0.15, -0.25], "bpm": 86.0, "genres": ["Bollywood", "Acoustic"], "language": "Hindi / Bollywood", "related_artists": ["Atif Aslam"]},
        "Eminem": {"vibe": [-0.25, 0.80], "bpm": 128.0, "genres": ["Hip-Hop", "Rap"], "language": "Global / English", "related_artists": ["Dr. Dre"]},
        "Alan Walker": {"vibe": [0.05, 0.65], "bpm": 126.0, "genres": ["EDM", "Electronic"], "language": "Global / English", "related_artists": ["Marshmello"]},
    }
    clusters = vc.cluster_artist_profiles(profiles, max_clusters=3)
    assert len(clusters) >= 2
    cluster_sets = [set(c["artists"]) for c in clusters]
    assert any({"Anuv Jain", "Arijit Singh"}.issubset(s) for s in cluster_sets)
    assert any("Eminem" in s for s in cluster_sets)


def test_discover_new_artists_excludes_picked_singers():
    profiles = {
        "Anuv Jain": {"name": "Anuv Jain", "vibe": [-0.25, -0.60], "bpm": 76.0, "genres": ["Indie"], "language": "Hindi / Bollywood", "related_artists": ["The Local Train", "Abdul Hannan"]},
    }
    fake_yt = [
        {"id": "v1", "title": "Alag Aasmaan", "artist": "Anuv Jain", "duration": 210, "thumbnail": "http://t/1"},
        {"id": "v2", "title": "Choo Lo", "artist": "The Local Train", "duration": 240, "thumbnail": "http://t/2"},
        {"id": "v3", "title": "Iraaday", "artist": "Abdul Hannan", "duration": 190, "thumbnail": "http://t/3"},
    ]
    with patch("frequency_matcher.ap.profile_artists_batch", return_value=profiles):
        with patch("frequency_matcher.dl.search_youtube", return_value=fake_yt):
            tracks = fm.discover_new_artists_tracks(["Anuv Jain"], count=10, force_refresh=True)

    artists = {t["artist"].lower() for t in tracks}
    assert "anuv jain" not in artists
    assert len(tracks) >= 1


def test_dashboard_includes_new_artists_shelf_when_cached():
    taste_seeds.save_taste_seeds(["Anuv Jain"])
    db.set_dashboard_shelf_cache(
        fm._cache_key_for_seeds(["Anuv Jain"], prefix="new_artists"),
        [{"id": "yt:v2", "video_id": "v2", "title": "Choo Lo", "artist": "The Local Train", "duration": 240, "is_online": True, "artwork_url": "http://t/2"}],
    )
    dash = rec.get_dashboard_recommendations(library_tracks=[], fast_only=True)
    assert "new_artists" in [s["id"] for s in dash["sections"]]
