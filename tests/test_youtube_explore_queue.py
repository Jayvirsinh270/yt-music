from unittest.mock import MagicMock, patch

import recommendation_engine as rec


def test_youtube_recommendation_batch_in_discovery_explore_mode(monkeypatch):
    """
    Verify playing a searched YouTube track with discovery_mode='discovery' (Explore)
    still builds a multi-track queue and prioritizes fresh/other artists.
    """
    rec._rec_cache.clear()
    # Isolate global YouTube RD throttle/cache state from earlier tests in the suite
    monkeypatch.setattr(rec.dl, "_rd_last_request_ts", 0.0)
    monkeypatch.setattr(rec.dl, "_rd_cooldown_until", 0.0)
    monkeypatch.setattr(rec.dl, "_rd_cache", {})
    monkeypatch.setattr(rec.dl, "_rd_inflight", set())

    rd_entries = [
        {"id": "v_same", "title": "Another Song - Arijit Singh", "uploader": "Arijit Singh", "duration": 210},
        {"id": "v_other1", "title": "Iraaday - Abdul Hannan", "uploader": "Abdul Hannan", "duration": 195},
        {"id": "v_other2", "title": "Choo Lo - The Local Train", "uploader": "The Local Train", "duration": 230},
    ]

    mock_ydl_instance = MagicMock()
    mock_ydl_instance.extract_info.return_value = {"entries": rd_entries}
    mock_ydl_ctx = MagicMock()
    mock_ydl_ctx.__enter__.return_value = mock_ydl_instance
    mock_ydl_ctx.__exit__.return_value = False

    fake_profile = {
        "name": "Arijit Singh",
        "related_artists": ["Atif Aslam", "Vishal Mishra"],
        "language": "Hindi / Bollywood",
    }
    fake_search = [
        {"id": "v_rel1", "title": "Pehli Nazar Mein", "artist": "Atif Aslam", "duration": 240, "thumbnail": "http://t/r1"},
        {"id": "v_rel2", "title": "Pehle Bhi Main", "artist": "Vishal Mishra", "duration": 225, "thumbnail": "http://t/r2"},
    ]

    with patch("yt_dlp.YoutubeDL", return_value=mock_ydl_ctx):
        with patch("artist_profiler.profile_artist", return_value=fake_profile):
            with patch("recommendation_engine.dl.search_youtube", return_value=fake_search):
                batch = rec.get_youtube_recommendation_batch(
                    title="Tum Hi Ho",
                    artist="Arijit Singh",
                    current_video_id="seed_vid_123",
                    count=10,
                    discovery_mode="discovery",
                )

    assert len(batch) >= 3
    # Non-seed artists must be prioritized ahead of same-artist RD tracks
    assert batch[0]["artist"].lower() != "arijit singh"
    assert all(t["rec_reason"] for t in batch)
