import time
import pytest

import db_store as db
import taste_seeds_service as taste_seeds


@pytest.fixture(autouse=True)
def reset_seeds_state():
    taste_seeds.clear_taste_seeds()
    conn = db.get_db()
    with conn:
        conn.execute("DELETE FROM track_play_stats")
        conn.execute("DELETE FROM favorites")
    yield
    taste_seeds.clear_taste_seeds()


def test_normalize_artist_list_dedup_and_bounds():
    raw = ["  Arijit   Singh ", "arijit singh", "", "X", "Anuv Jain", None, 123]
    cleaned = taste_seeds.normalize_artist_list(raw)
    assert cleaned == ["Arijit Singh", "Anuv Jain"]

    many = [f"Artist {i}" for i in range(25)]
    assert len(taste_seeds.normalize_artist_list(many)) == 12


def test_onboarding_needed_on_fresh_db_and_after_save():
    assert taste_seeds.is_onboarding_needed() is True

    saved = taste_seeds.save_taste_seeds(["Arijit Singh", "Anuv Jain", "The Weeknd"])
    assert saved["onboarded"] is True
    assert saved["skipped"] is False
    assert saved["seed_artists"] == ["Arijit Singh", "Anuv Jain", "The Weeknd"]
    assert taste_seeds.is_onboarding_needed() is False


def test_onboarding_skip_marks_onboarded():
    saved = taste_seeds.save_taste_seeds([], skipped=True)
    assert saved["onboarded"] is True
    assert saved["skipped"] is True
    assert saved["seed_artists"] == []
    assert taste_seeds.is_onboarding_needed() is False


def test_corrupted_json_falls_back_safely():
    db.set_app_state("taste_seeds_profile", "{not-valid-json")
    profile = taste_seeds.get_taste_seeds()
    assert profile["onboarded"] is False
    assert profile["seed_artists"] == []


def test_seed_weight_decay_as_real_plays_grow():
    taste_seeds.save_taste_seeds(["Arijit Singh", "Prateek Kuhad"])
    assert taste_seeds.get_seed_decay_factor() == 1.0
    w_initial = taste_seeds.get_active_seed_weights()
    assert w_initial["Arijit Singh"] > w_initial["Prateek Kuhad"]

    conn = db.get_db()
    with conn:
        conn.execute(
            """
            INSERT INTO track_play_stats (track_id, play_count, skip_count, total_play_time, completion_rate, last_played_at)
            VALUES ('t1', 25, 0, 5000.0, 1.0, ?)
            """,
            (time.time(),),
        )
    assert taste_seeds.get_seed_decay_factor() == 0.15
    w_decayed = taste_seeds.get_active_seed_weights()
    assert w_decayed["Arijit Singh"] < w_initial["Arijit Singh"]


def test_list_onboarding_artists_filter():
    all_data = taste_seeds.list_onboarding_artists()
    assert "All" in all_data["categories"]
    assert len(all_data["artists"]) >= 20

    filtered = taste_seeds.list_onboarding_artists(query="arijit")
    assert len(filtered["artists"]) == 1
    assert filtered["artists"][0]["name"] == "Arijit Singh"

    punjabi = taste_seeds.list_onboarding_artists(category="Punjabi")
    assert len(punjabi["artists"]) >= 3
    assert all(a["category"] == "Punjabi" for a in punjabi["artists"])


def test_onboarding_flask_endpoints():
    from web_app import app

    client = app.test_client()

    res = client.get("/api/onboarding/status")
    assert res.status_code == 200
    assert res.get_json()["needs_onboarding"] is True

    res_artists = client.get("/api/onboarding/artists?category=Punjabi")
    assert res_artists.status_code == 200
    assert len(res_artists.get_json()["artists"]) >= 3

    res_bad = client.post("/api/onboarding/seeds", json={"artists": []})
    assert res_bad.status_code == 400

    res_ok = client.post("/api/onboarding/seeds", json={"artists": ["Arijit Singh", "Anuv Jain", "Coldplay"]})
    assert res_ok.status_code == 200
    assert res_ok.get_json()["needs_onboarding"] is False

    res_status2 = client.get("/api/onboarding/status")
    assert res_status2.get_json()["needs_onboarding"] is False
    assert res_status2.get_json()["seed_artists"] == ["Arijit Singh", "Anuv Jain", "Coldplay"]
