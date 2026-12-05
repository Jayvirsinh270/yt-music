"""
taste_seeds_service.py — Modular Cold-Start Taste Seed & Onboarding Store

Manages first-launch singer selection, curated artist catalog, persistent seed
storage in SQLite (`app_state`), and graceful seed-weight decay as real
listening history grows.

Design principles:
  - Decoupled from YouTube/networking so it never blocks or crashes on offline setups.
  - Every DB read/write is fault-isolated with safe deterministic fallbacks.
  - Clean contract consumed by `web_app.py` (API) and `recommendation_engine.py` (Step 2+).
"""

from __future__ import annotations

import json
import time
from typing import Any

import db_store as db

_APP_STATE_KEY = "taste_seeds_profile"
_MAX_SEED_ARTISTS = 12
_DECAY_PLAYS_THRESHOLD = 20  # Real plays after which seed weight decays to minimum
_MIN_DECAY_FACTOR = 0.15

# Curated starter artists organized by vibe/region for instant zero-network onboarding UI
CURATED_ONBOARDING_ARTISTS: list[dict[str, Any]] = [
    # Hindi & Bollywood
    {"name": "Arijit Singh", "category": "Hindi & Bollywood", "genres": ["Bollywood", "Romantic", "Acoustic"], "vibe": [-0.15, -0.25], "bpm_hint": 86, "accent": "#e11d48"},
    {"name": "Atif Aslam", "category": "Hindi & Bollywood", "genres": ["Bollywood", "Pop", "Acoustic"], "vibe": [-0.10, -0.15], "bpm_hint": 92, "accent": "#f43f5e"},
    {"name": "Pritam", "category": "Hindi & Bollywood", "genres": ["Bollywood", "Pop", "Dance"], "vibe": [0.35, 0.30], "bpm_hint": 112, "accent": "#f97316"},
    {"name": "Shreya Ghoshal", "category": "Hindi & Bollywood", "genres": ["Bollywood", "Classical", "Romantic"], "vibe": [0.20, -0.30], "bpm_hint": 82, "accent": "#ec4899"},
    {"name": "Vishal Mishra", "category": "Hindi & Bollywood", "genres": ["Bollywood", "Acoustic", "Romantic"], "vibe": [-0.20, -0.35], "bpm_hint": 84, "accent": "#fb7185"},
    {"name": "KK", "category": "Hindi & Bollywood", "genres": ["Bollywood", "Rock", "Nostalgic"], "vibe": [0.10, 0.15], "bpm_hint": 102, "accent": "#d97706"},
    {"name": "Mohit Chauhan", "category": "Hindi & Bollywood", "genres": ["Bollywood", "Folk", "Acoustic"], "vibe": [0.15, -0.25], "bpm_hint": 90, "accent": "#ea580c"},
    {"name": "A.R. Rahman", "category": "Hindi & Bollywood", "genres": ["Soundtrack", "Classical", "Fusion"], "vibe": [0.25, 0.10], "bpm_hint": 98, "accent": "#0ea5e9"},
    # Indie & Lo-Fi
    {"name": "Anuv Jain", "category": "Indie & Lo-Fi", "genres": ["Indie", "Acoustic", "Lo-Fi"], "vibe": [-0.25, -0.60], "bpm_hint": 76, "accent": "#10b981"},
    {"name": "Aditya Rikhari", "category": "Indie & Lo-Fi", "genres": ["Indie", "Pop", "Chill"], "vibe": [-0.10, -0.40], "bpm_hint": 84, "accent": "#14b8a6"},
    {"name": "Prateek Kuhad", "category": "Indie & Lo-Fi", "genres": ["Indie", "Acoustic", "Folk"], "vibe": [-0.20, -0.55], "bpm_hint": 78, "accent": "#059669"},
    {"name": "Maanu", "category": "Indie & Lo-Fi", "genres": ["Indie", "R&B", "Chill"], "vibe": [0.05, -0.35], "bpm_hint": 88, "accent": "#22c55e"},
    {"name": "Lana Del Rey", "category": "Indie & Lo-Fi", "genres": ["Dream Pop", "Indie", "Melancholic"], "vibe": [-0.45, -0.50], "bpm_hint": 74, "accent": "#6366f1"},
    # Punjabi
    {"name": "Diljit Dosanjh", "category": "Punjabi", "genres": ["Punjabi", "Pop", "Dance"], "vibe": [0.65, 0.70], "bpm_hint": 122, "accent": "#eab308"},
    {"name": "AP Dhillon", "category": "Punjabi", "genres": ["Punjabi", "Hip-Hop", "Synth"], "vibe": [0.15, 0.50], "bpm_hint": 110, "accent": "#8b5cf6"},
    {"name": "Karan Aujla", "category": "Punjabi", "genres": ["Punjabi", "Hip-Hop", "Trap"], "vibe": [0.20, 0.65], "bpm_hint": 118, "accent": "#a855f7"},
    {"name": "Shubh", "category": "Punjabi", "genres": ["Punjabi", "Hip-Hop", "Bass"], "vibe": [-0.10, 0.60], "bpm_hint": 114, "accent": "#7c3aed"},
    # Global Pop
    {"name": "The Weeknd", "category": "Global Pop", "genres": ["Synthwave", "R&B", "Pop"], "vibe": [-0.15, 0.45], "bpm_hint": 116, "accent": "#dc2626"},
    {"name": "Taylor Swift", "category": "Global Pop", "genres": ["Pop", "Indie Pop", "Acoustic"], "vibe": [0.40, 0.25], "bpm_hint": 110, "accent": "#f59e0b"},
    {"name": "Ed Sheeran", "category": "Global Pop", "genres": ["Pop", "Acoustic", "Folk"], "vibe": [0.30, -0.10], "bpm_hint": 95, "accent": "#3b82f6"},
    {"name": "Dua Lipa", "category": "Global Pop", "genres": ["Dance Pop", "Disco", "Electronic"], "vibe": [0.70, 0.75], "bpm_hint": 124, "accent": "#ec4899"},
    {"name": "Billie Eilish", "category": "Global Pop", "genres": ["Alt Pop", "Dark Pop", "Lo-Fi"], "vibe": [-0.40, -0.25], "bpm_hint": 82, "accent": "#16a34a"},
    {"name": "Bruno Mars", "category": "Global Pop", "genres": ["Pop", "Funk", "R&B"], "vibe": [0.75, 0.60], "bpm_hint": 115, "accent": "#f59e0b"},
    # Hip-Hop & R&B
    {"name": "Drake", "category": "Hip-Hop & R&B", "genres": ["Hip-Hop", "R&B", "Trap"], "vibe": [-0.10, 0.30], "bpm_hint": 98, "accent": "#4f46e5"},
    {"name": "Post Malone", "category": "Hip-Hop & R&B", "genres": ["Hip-Hop", "Pop", "Melodic Rap"], "vibe": [-0.15, 0.25], "bpm_hint": 100, "accent": "#6d28d9"},
    {"name": "Eminem", "category": "Hip-Hop & R&B", "genres": ["Hip-Hop", "Rap", "High Energy"], "vibe": [-0.25, 0.80], "bpm_hint": 128, "accent": "#334155"},
    {"name": "KR$NA", "category": "Hip-Hop & R&B", "genres": ["Desi Hip-Hop", "Rap", "Trap"], "vibe": [-0.20, 0.75], "bpm_hint": 124, "accent": "#475569"},
    {"name": "Seedhe Maut", "category": "Hip-Hop & R&B", "genres": ["Desi Hip-Hop", "Rap", "Underground"], "vibe": [-0.15, 0.80], "bpm_hint": 130, "accent": "#0f766e"},
    # Rock & Electronic
    {"name": "Coldplay", "category": "Rock & Electronic", "genres": ["Alt Rock", "Pop Rock", "Ambient"], "vibe": [0.35, 0.15], "bpm_hint": 105, "accent": "#0284c7"},
    {"name": "Imagine Dragons", "category": "Rock & Electronic", "genres": ["Pop Rock", "Anthem", "High Energy"], "vibe": [0.20, 0.80], "bpm_hint": 125, "accent": "#2563eb"},
    {"name": "Alan Walker", "category": "Rock & Electronic", "genres": ["EDM", "Electronic", "Melodic"], "vibe": [0.05, 0.65], "bpm_hint": 126, "accent": "#06b6d4"},
    {"name": "Linkin Park", "category": "Rock & Electronic", "genres": ["Rock", "Nu Metal", "Alt Rock"], "vibe": [-0.45, 0.85], "bpm_hint": 132, "accent": "#b91c1c"},
]


def _default_profile() -> dict[str, Any]:
    return {
        "onboarded": False,
        "skipped": False,
        "seed_artists": [],
        "seed_created_at": 0.0,
        "seed_updated_at": 0.0,
    }


def normalize_artist_list(artists: list[str] | tuple[str, ...] | None) -> list[str]:
    """Deduplicates, trims, and bounds a list of artist names."""
    if not artists or not isinstance(artists, (list, tuple)):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in artists:
        if not isinstance(raw, str):
            continue
        name = " ".join(raw.split()).strip()
        if not name or len(name) < 2 or len(name) > 80:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(name)
        if len(cleaned) >= _MAX_SEED_ARTISTS:
            break
    return cleaned


def get_taste_seeds() -> dict[str, Any]:
    """
    Loads the persisted onboarding/seed profile from SQLite `app_state`.
    Always returns a valid dict even if the DB is unavailable or JSON is malformed.
    """
    default = _default_profile()
    try:
        raw = db.get_app_state(_APP_STATE_KEY, "")
        if not raw:
            return default
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return default
        return {
            "onboarded": bool(parsed.get("onboarded", False)),
            "skipped": bool(parsed.get("skipped", False)),
            "seed_artists": normalize_artist_list(parsed.get("seed_artists")),
            "seed_created_at": float(parsed.get("seed_created_at") or 0.0),
            "seed_updated_at": float(parsed.get("seed_updated_at") or 0.0),
        }
    except Exception:
        return default


def save_taste_seeds(artists: list[str] | None = None, skipped: bool = False) -> dict[str, Any]:
    """
    Persists selected seed artists (or skipped state) to SQLite `app_state`
    and invalidates cached dashboard shelves so recommendations rebuild cleanly.
    """
    existing = get_taste_seeds()
    now = time.time()
    cleaned = normalize_artist_list(artists)

    profile = {
        "onboarded": True,
        "skipped": bool(skipped and not cleaned),
        "seed_artists": cleaned,
        "seed_created_at": existing.get("seed_created_at") or now,
        "seed_updated_at": now,
    }
    try:
        db.set_app_state(_APP_STATE_KEY, json.dumps(profile))
    except Exception as exc:
        print(f"[TasteSeeds] Failed to persist profile: {exc}")

    try:
        db.invalidate_dashboard_cache()
    except Exception:
        pass

    try:
        import recommendation_engine as rec
        rec.invalidate_taste_profile_cache()
    except Exception:
        pass

    return profile


def clear_taste_seeds() -> dict[str, Any]:
    """Resets onboarding state (useful for testing or re-running onboarding)."""
    default = _default_profile()
    try:
        db.set_app_state(_APP_STATE_KEY, json.dumps(default))
        db.invalidate_dashboard_cache()
    except Exception:
        pass
    return default


def _count_real_play_signals() -> int:
    """Safely counts real user listening signals (plays + favorites) in SQLite."""
    try:
        conn = db.get_db()
        cur = conn.cursor()
        cur.execute("SELECT COALESCE(SUM(play_count), 0) AS total_plays FROM track_play_stats")
        row = cur.fetchone()
        plays = int(row["total_plays"]) if row and row["total_plays"] is not None else 0

        cur.execute("SELECT COUNT(*) AS fav_cnt FROM favorites")
        frow = cur.fetchone()
        favs = int(frow["fav_cnt"]) if frow and frow["fav_cnt"] is not None else 0
        return plays + (favs * 2)
    except Exception:
        return 0


def is_onboarding_needed() -> bool:
    """
    Returns True only when the user has not completed/skipped onboarding AND
    has minimal real listening history (< 3 play/favorite signals).
    """
    profile = get_taste_seeds()
    if profile.get("onboarded"):
        return False
    return _count_real_play_signals() < 3


def get_seed_decay_factor() -> float:
    """
    Returns a multiplier in [_MIN_DECAY_FACTOR, 1.0].
    1.0 on day 1 (0 plays), gradually decaying as real listening history grows.
    """
    signals = _count_real_play_signals()
    if signals <= 0:
        return 1.0
    ratio = min(1.0, signals / float(_DECAY_PLAYS_THRESHOLD))
    return round(max(_MIN_DECAY_FACTOR, 1.0 - ratio * (1.0 - _MIN_DECAY_FACTOR)), 3)


def get_active_seed_weights(base_weight: float = 55.0) -> dict[str, float]:
    """
    Returns {artist_name: decayed_weight} for the user's selected seed artists.
    Earlier-picked artists get slightly higher priority as primary anchors.
    Short-circuits immediately when no seed artists are stored.
    """
    profile = get_taste_seeds()
    artists = profile.get("seed_artists") or []
    if not artists:
        return {}
    decay = get_seed_decay_factor()
    weights: dict[str, float] = {}
    for idx, artist in enumerate(artists):
        rank_bonus = max(0.75, 1.0 - idx * 0.04)
        weights[artist] = round(base_weight * decay * rank_bonus, 2)
    return weights


def get_curated_artist_metadata(artist_name: str) -> dict[str, Any] | None:
    """Looks up curated metadata (genres, vibe, bpm_hint) for a given artist name."""
    target = (artist_name or "").strip().lower()
    if not target:
        return None
    for item in CURATED_ONBOARDING_ARTISTS:
        if item["name"].lower() == target:
            return dict(item)
    return None


def list_onboarding_artists(query: str = "", category: str = "") -> dict[str, Any]:
    """
    Returns curated onboarding artists filtered by optional search query and category,
    plus the distinct category list.
    """
    categories = ["All"]
    for item in CURATED_ONBOARDING_ARTISTS:
        cat = item["category"]
        if cat not in categories:
            categories.append(cat)

    q_low = (query or "").strip().lower()
    cat_low = (category or "").strip().lower()

    results = []
    for item in CURATED_ONBOARDING_ARTISTS:
        if cat_low and cat_low != "all" and item["category"].lower() != cat_low:
            continue
        if q_low:
            haystack = f"{item['name']} {item['category']} {' '.join(item['genres'])}".lower()
            if q_low not in haystack:
                continue
        results.append(dict(item))

    return {
        "categories": categories,
        "artists": results,
    }
