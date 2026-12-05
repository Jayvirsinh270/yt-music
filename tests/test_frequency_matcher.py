from unittest.mock import patch
import pytest

import db_store as db
import frequency_matcher as fm
import recommendation_engine as rec
import taste_seeds_service as taste_seeds


@pytest.fixture(autouse=True)
def reset_state():
    taste_seeds.clear_taste_seeds()
    db.invalidate_dashboard_cache()
    conn = db.get_db()
    with conn:
        conn.execute("DELETE FROM track_play_stats")
        conn.execute("DELETE FROM favorites")
        conn.execute("DELETE FROM tracks_meta")
    yield
    taste_seeds.clear_taste_seeds()
    db.invalidate_dashboard_cache()


def test_compute_seed_frequency_profile_uses_curated_hints():
    profile = fm.compute_seed_frequency_profile(["Anuv Jain", "Prateek Kuhad"])
    assert profile["seed_artists"] == ["Anuv Jain", "Prateek Kuhad"]
    assert profile["target_vibe_y"] < 0  # Both are chill/acoustic
    assert 70.0 <= profile["target_bpm"] <= 85.0
    assert "Acoustic" in profile["target_genres"] or "Indie" in profile["target_genres"]


def test_discover_frequency_matched_tracks_enforces_diversity_and_caches():
    fake_search_results = [
        {"id": "vid1", "title": "Alag Aasmaan", "artist": "Anuv Jain", "duration": 210, "thumbnail": "http://t/1"},
        {"id": "vid2", "title": "Baarishein", "artist": "Anuv Jain", "duration": 205, "thumbnail": "http://t/2"},
        {"id": "vid3", "title": "Husn", "artist": "Anuv Jain", "duration": 220, "thumbnail": "http://t/3"},
        {"id": "vid4", "title": "Kasoor", "artist": "Prateek Kuhad", "duration": 195, "thumbnail": "http://t/4"},
        {"id": "vid5", "title": "Kho Gaye Hum Kahan", "artist": "Jasleen Royal", "duration": 230, "thumbnail": "http://t/5"},
        {"id": "vid6", "title": "Choo Lo", "artist": "The Local Train", "duration": 240, "thumbnail": "http://t/6"},
        {"id": "vid7", "title": "Faasle", "artist": "Aditya Rikhari", "duration": 200, "thumbnail": "http://t/7"},
    ]

    with patch("frequency_matcher.dl.search_youtube", return_value=fake_search_results):
        with patch("frequency_matcher._fetch_artist_seed_and_rd", side_effect=lambda art, per_artist_limit=10: (
            [{"id": "yt:vid1", "video_id": "vid1", "title": "Alag Aasmaan", "artist": art, "duration": 210, "is_online": True, "artwork_url": "http://t/1"}],
            [
                {"id": "yt:vid2", "video_id": "vid2", "title": "Baarishein", "artist": "Anuv Jain", "duration": 205, "is_online": True, "artwork_url": "http://t/2"},
                {"id": "yt:vid3", "video_id": "vid3", "title": "Husn", "artist": "Anuv Jain", "duration": 220, "is_online": True, "artwork_url": "http://t/3"},
                {"id": "yt:vid5", "video_id": "vid5", "title": "Kho Gaye Hum Kahan", "artist": "Jasleen Royal", "duration": 230, "is_online": True, "artwork_url": "http://t/5"},
                {"id": "yt:vid6", "video_id": "vid6", "title": "Choo Lo", "artist": "The Local Train", "duration": 240, "is_online": True, "artwork_url": "http://t/6"},
            ],
        )):
            tracks = fm.discover_frequency_matched_tracks(["Anuv Jain", "Prateek Kuhad"], count=10, force_refresh=True)

    assert len(tracks) >= 4
    # Diversity cap: no single artist appears more than twice
    counts = {}
    for t in tracks:
        a = (t.get("artist") or "").lower()
        counts[a] = counts.get(a, 0) + 1
    assert all(c <= 2 for c in counts.values())
    # Must include non-seed artists
    artists_lower = {t["artist"].lower() for t in tracks}
    assert "jasleen royal" in artists_lower or "the local train" in artists_lower


def test_offline_failure_falls_back_to_local_tracks():
    local_tracks = [
        {"id": "local_1", "title": "Acoustic Rain", "artist": "Indie Soul", "genre": "Acoustic", "duration": 180},
        {"id": "local_2", "title": "Midnight Coffee", "artist": "Lo-Fi Beats", "genre": "Lo-Fi", "duration": 200},
    ]
    with patch("frequency_matcher.dl.search_youtube", side_effect=RuntimeError("No network")):
        tracks = fm.discover_frequency_matched_tracks(
            ["Anuv Jain"],
            count=5,
            local_tracks=local_tracks,
            force_refresh=True,
        )
    assert len(tracks) == 2
    assert {t["id"] for t in tracks} == {"local_1", "local_2"}


def test_dashboard_populated_on_cold_start_when_seeded():
    taste_seeds.save_taste_seeds(["Arijit Singh", "Anuv Jain"])
    seeded_tracks = [
        {"id": "yt:s1", "video_id": "s1", "title": "Tum Hi Ho", "artist": "Arijit Singh", "duration": 240, "is_online": True, "artwork_url": "http://t/s1"},
        {"id": "yt:s2", "video_id": "s2", "title": "Choo Lo", "artist": "The Local Train", "duration": 230, "is_online": True, "artwork_url": "http://t/s2"},
        {"id": "yt:s3", "video_id": "s3", "title": "Iraaday", "artist": "Abdul Hannan", "duration": 190, "is_online": True, "artwork_url": "http://t/s3"},
    ]
    db.set_dashboard_shelf_cache(fm._cache_key_for_seeds(["Arijit Singh", "Anuv Jain"]), seeded_tracks)

    profile = rec.compute_user_taste_profile(days=30, force_refresh=True)
    assert profile["top_artist_name"] == "Arijit Singh"

    dash = rec.get_dashboard_recommendations(library_tracks=[], fast_only=True)
    section_ids = [s["id"] for s in dash["sections"]]
    assert "frequency_match" in section_ids
    assert len(dash["quick_grid"]) > 0
    assert len(dash["circadian_capsule"].get("tracks", [])) > 0
