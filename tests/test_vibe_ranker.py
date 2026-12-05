import pytest

import vibe_ranker as vr


@pytest.fixture(autouse=True)
def reset_ranker():
    vr.reset_model()
    yield
    vr.reset_model()


def test_pretrained_prior_loads_and_ranks_correctly():
    model = vr.get_model()
    assert model["updates"] == 0
    assert model["weights"]["vibe_similarity"] > 0

    strong_match = {
        "vibe_similarity": 0.95,
        "bpm_proximity": 0.90,
        "genre_match": 1.0,
        "language_match": 1.0,
        "is_new_artist": 1.0,
        "studio_quality": 1.0,
    }
    weak_match = {
        "vibe_similarity": 0.10,
        "bpm_proximity": 0.15,
        "genre_match": 0.0,
        "language_match": 0.0,
        "is_new_artist": 0.0,
        "studio_quality": 0.5,
    }
    assert vr.score_features(strong_match) > 85.0
    assert vr.score_features(weak_match) < 25.0


def test_online_sgd_updates_and_persists():
    before = vr.get_model()
    assert before["updates"] == 0

    ran = vr.record_track_feedback(
        "play_complete",
        completion_rate=0.95,
        track_meta={"title": "Official Audio", "is_online": True, "vibe_similarity": 0.9, "is_new_artist": 1.0},
    )
    assert ran is True
    after = vr.get_model()
    assert after["updates"] == 1
    assert after["weights"] != before["weights"]

    # Clear in-memory cache and verify SQLite persistence
    vr._cached_model = None
    reloaded = vr.get_model()
    assert reloaded["updates"] == 1
    assert reloaded["weights"] == after["weights"]


def test_early_skip_lowers_score_for_similar_profile():
    feat = {
        "vibe_similarity": 0.2,
        "bpm_proximity": 0.2,
        "genre_match": 0.0,
        "language_match": 0.0,
        "is_new_artist": 1.0,
        "studio_quality": 1.0,
    }
    s_before = vr.score_features(feat)
    for _ in range(5):
        vr.update_online(feat, label=0.0)
    s_after = vr.score_features(feat)
    assert s_after < s_before
