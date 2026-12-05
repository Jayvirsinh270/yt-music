"""
artist_profiler.py — Universal Dynamic Artist Profiler & Language/Scene Detector

Profiles ANY artist worldwide (not just curated presets) using fault-isolated
metadata lookups (Deezer public API -> iTunes Search API -> local curated/heuristic
fallback), detects language/cultural scene, and caches compact profiles in SQLite
(`dashboard_cache`) for 7 days so repeated lookups are instant and browser memory
stays untouched.

Design principles:
  - Strict 2.5s network timeouts per external call; never blocks offline setups.
  - Compact SQLite caching (7-day TTL) keeps server & browser overhead minimal.
  - Zero heavy dependencies (uses `requests` + stdlib).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any

import requests

import db_store as db
import taste_seeds_service as taste_seeds

_PROFILE_TTL_SECONDS = 7 * 86400.0  # 7 days
_HTTP_TIMEOUT = 2.5

# Unicode script ranges for fast zero-network language/scene detection
_SCRIPT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\u0900-\u097F]"), "Hindi / Bollywood"),
    (re.compile(r"[\u0A00-\u0A7F]"), "Punjabi"),
    (re.compile(r"[\u0B80-\u0BFF]"), "Tamil"),
    (re.compile(r"[\u0C00-\u0C7F]"), "Telugu"),
    (re.compile(r"[\u3040-\u30FF\u31F0-\u31FF]"), "Japanese / J-Pop"),
    (re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF]"), "Korean / K-Pop"),
    (re.compile(r"[\u0600-\u06FF]"), "Arabic / Sufi"),
    (re.compile(r"[\u0400-\u04FF]"), "Eastern European"),
]

_SCENE_KEYWORD_MAP: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(bollywood|hindi|desi|ghazal|qawwali|sufi|t-series|zee music)\b", re.I), "Hindi / Bollywood"),
    (re.compile(r"\b(punjabi|bhangra|sidhu|diljit|ap dhillon|karan aujla)\b", re.I), "Punjabi"),
    (re.compile(r"\b(tamil|kollywood|telugu|tollywood|malayalam|kannada)\b", re.I), "South Indian"),
    (re.compile(r"\b(k-?pop|korean|bts|blackpink|stray kids|newjeans)\b", re.I), "Korean / K-Pop"),
    (re.compile(r"\b(j-?pop|anime|ost|japanese|vocaloid|yoasobi)\b", re.I), "Japanese / J-Pop"),
    (re.compile(r"\b(reggaeton|latin|bachata|urbano|spanish|corridos)\b", re.I), "Latin / Spanish"),
    (re.compile(r"\b(lo-?fi|instrumental|ambient|classical|piano|study beats)\b", re.I), "Instrumental / Chill"),
]

_GENRE_VIBE_HINTS: dict[str, tuple[float, float, float]] = {
    "pop": (0.35, 0.30, 114.0),
    "dance": (0.65, 0.75, 124.0),
    "electronic": (0.20, 0.70, 124.0),
    "edm": (0.30, 0.80, 128.0),
    "hip-hop": (-0.05, 0.50, 98.0),
    "rap": (-0.15, 0.65, 110.0),
    "r&b": (0.05, -0.15, 90.0),
    "soul": (0.10, -0.20, 88.0),
    "rock": (-0.10, 0.65, 122.0),
    "metal": (-0.50, 0.90, 138.0),
    "indie": (-0.10, -0.25, 92.0),
    "acoustic": (0.10, -0.45, 84.0),
    "folk": (0.15, -0.35, 88.0),
    "lo-fi": (-0.15, -0.65, 76.0),
    "jazz": (0.20, -0.35, 92.0),
    "classical": (0.10, -0.55, 78.0),
    "bollywood": (0.05, -0.05, 96.0),
    "latin": (0.60, 0.65, 108.0),
    "j-pop": (0.40, 0.60, 126.0),
    "k-pop": (0.50, 0.70, 122.0),
    "anime": (0.25, 0.65, 128.0),
}


def detect_language_scene(texts: list[str] | str) -> str:
    """
    Infers the primary language/cultural scene from artist names, genres, or
    track titles. Fast O(N) pure-Python check; defaults to 'Global / English'.
    """
    joined = " ".join(texts) if isinstance(texts, list) else str(texts or "")
    if not joined.strip():
        return "Global / English"

    for pat, label in _SCRIPT_PATTERNS:
        if pat.search(joined):
            return label

    for pat, label in _SCENE_KEYWORD_MAP:
        if pat.search(joined):
            return label

    return "Global / English"


_GENRE_PRIORS_PATH = Path(__file__).resolve().parent / "models" / "genre_vibe_priors.json"
_LOADED_GENRE_PRIORS: dict[str, tuple[float, float, float]] | None = None


def _get_genre_priors() -> dict[str, tuple[float, float, float]]:
    """Loads the 6.5 KB empirical 114-genre vibe/BPM priors (cached in memory)."""
    global _LOADED_GENRE_PRIORS
    if _LOADED_GENRE_PRIORS is not None:
        return _LOADED_GENRE_PRIORS
    merged = dict(_GENRE_VIBE_HINTS)
    try:
        if _GENRE_PRIORS_PATH.exists():
            raw = json.loads(_GENRE_PRIORS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for g, vals in raw.items():
                    if isinstance(vals, list) and len(vals) >= 3:
                        merged[g.lower()] = (float(vals[0]), float(vals[1]), float(vals[2]))
    except Exception:
        pass
    _LOADED_GENRE_PRIORS = merged
    return merged


def _vibe_from_genres(genres: list[str]) -> tuple[list[float], float]:
    """Computes (valence, energy) and BPM from empirical 114-genre priors + fallback hints."""
    priors = _get_genre_priors()
    vx_sum, vy_sum, bpm_sum, hits = 0.0, 0.0, 0.0, 0
    for g in genres:
        g_low = g.lower().strip()
        if g_low in priors:
            vx, vy, bpm = priors[g_low]
            vx_sum += vx
            vy_sum += vy
            bpm_sum += bpm
            hits += 1
            continue
        for key, (vx, vy, bpm) in priors.items():
            if key in g_low or g_low in key:
                vx_sum += vx
                vy_sum += vy
                bpm_sum += bpm
                hits += 1
                break
    if hits == 0:
        return [0.0, 0.0], 100.0
    return [round(vx_sum / hits, 3), round(vy_sum / hits, 3)], round(bpm_sum / hits, 1)


def _profile_cache_key(artist_name: str) -> str:
    norm = " ".join((artist_name or "").split()).strip().lower()
    digest = hashlib.md5(norm.encode("utf-8")).hexdigest()[:12]
    return f"artist_prof_{digest}"


def _fetch_deezer_artist_profile(artist_name: str) -> dict[str, Any] | None:
    """
    Queries Deezer's free public API for artist photo, top track BPMs, and
    related artists. Returns None on any error or miss.
    """
    try:
        r = requests.get(
            "https://api.deezer.com/search/artist",
            params={"q": artist_name, "limit": 3},
            timeout=_HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        data = r.json().get("data") or []
        if not data:
            return None

        # Prefer exact/closest name match
        target_low = artist_name.strip().lower()
        chosen = next((a for a in data if (a.get("name") or "").strip().lower() == target_low), data[0])
        artist_id = chosen.get("id")
        if not artist_id:
            return None

        image_url = chosen.get("picture_medium") or chosen.get("picture") or ""
        canonical_name = chosen.get("name") or artist_name

        # Fetch top tracks (for real BPM & track titles) and related artists in parallel
        top_titles: list[str] = []
        bpms: list[float] = []
        related: list[str] = []

        def _get_top():
            tr = requests.get(
                f"https://api.deezer.com/artist/{artist_id}/top",
                params={"limit": 5},
                timeout=_HTTP_TIMEOUT,
            )
            if tr.status_code == 200:
                return tr.json().get("data") or []
            return []

        def _get_rel():
            rr = requests.get(
                f"https://api.deezer.com/artist/{artist_id}/related",
                params={"limit": 8},
                timeout=_HTTP_TIMEOUT,
            )
            if rr.status_code == 200:
                return rr.json().get("data") or []
            return []

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_top = pool.submit(_get_top)
            f_rel = pool.submit(_get_rel)
            top_data = f_top.result(timeout=_HTTP_TIMEOUT + 0.5)
            rel_data = f_rel.result(timeout=_HTTP_TIMEOUT + 0.5)

        for t in top_data:
            if t.get("title"):
                top_titles.append(t["title"])
            bpm_val = float(t.get("bpm") or 0.0)
            if 45.0 <= bpm_val <= 220.0:
                bpms.append(bpm_val)

        for ra in rel_data:
            rname = (ra.get("name") or "").strip()
            if rname and rname.lower() != canonical_name.lower():
                related.append(rname)

        return {
            "name": canonical_name,
            "image_url": image_url,
            "top_titles": top_titles,
            "bpms": bpms,
            "related_artists": related[:8],
            "source": "deezer",
        }
    except Exception:
        return None


def _fetch_itunes_artist_profile(artist_name: str) -> dict[str, Any] | None:
    """
    Queries Apple iTunes Search API (no key required) for genre, country, and
    artwork. Returns None on any error or miss.
    """
    try:
        r = requests.get(
            "https://itunes.apple.com/search",
            params={"term": artist_name, "entity": "song", "limit": 5},
            timeout=_HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        results = r.json().get("results") or []
        if not results:
            return None

        genres: list[str] = []
        titles: list[str] = []
        artwork = ""
        country = ""
        for item in results:
            g = (item.get("primaryGenreName") or "").strip()
            if g and g not in genres:
                genres.append(g)
            t = (item.get("trackName") or "").strip()
            if t:
                titles.append(t)
            if not artwork and item.get("artworkUrl100"):
                artwork = item["artworkUrl100"]
            if not country and item.get("country"):
                country = item["country"]

        return {
            "genres": genres[:4],
            "top_titles": titles[:5],
            "image_url": artwork,
            "country": country,
            "source": "itunes",
        }
    except Exception:
        return None


def profile_artist(artist_name: str, force_refresh: bool = False) -> dict[str, Any]:
    """
    Returns a complete, cached profile for ANY artist worldwide:
      {name, image_url, genres, vibe, bpm, language, related_artists, source, updated_at}
    Never raises; falls back gracefully when offline.
    """
    clean_name = " ".join((artist_name or "").split()).strip()
    if not clean_name:
        return {
            "name": "",
            "image_url": "",
            "genres": ["Pop"],
            "vibe": [0.0, 0.0],
            "bpm": 100.0,
            "language": "Global / English",
            "related_artists": [],
            "source": "empty",
            "updated_at": time.time(),
        }

    cache_key = _profile_cache_key(clean_name)
    if not force_refresh:
        try:
            cached = db.get_dashboard_shelf_cache(cache_key, max_age_seconds=_PROFILE_TTL_SECONDS)
            if isinstance(cached, dict) and cached.get("name"):
                return cached
        except Exception:
            pass

    curated = taste_seeds.get_curated_artist_metadata(clean_name)
    deezer_data = _fetch_deezer_artist_profile(clean_name)
    itunes_data = _fetch_itunes_artist_profile(clean_name)

    genres: list[str] = []
    if curated and curated.get("genres"):
        genres.extend(curated["genres"])
    if itunes_data and itunes_data.get("genres"):
        for g in itunes_data["genres"]:
            if g not in genres:
                genres.append(g)
    if not genres:
        genres = ["Pop"]

    top_titles = (
        (deezer_data or {}).get("top_titles", [])
        + (itunes_data or {}).get("top_titles", [])
    )
    language = detect_language_scene(
        [clean_name] + genres + top_titles + ([curated["category"]] if curated else [])
    )

    if curated and curated.get("vibe"):
        vibe = list(curated["vibe"])
    else:
        vibe, _ = _vibe_from_genres(genres)

    deezer_bpms = (deezer_data or {}).get("bpms") or []
    if deezer_bpms:
        bpm = round(sum(deezer_bpms) / len(deezer_bpms), 1)
    elif curated and curated.get("bpm_hint"):
        bpm = float(curated["bpm_hint"])
    else:
        _, bpm = _vibe_from_genres(genres)

    image_url = (
        (deezer_data or {}).get("image_url")
        or (itunes_data or {}).get("image_url")
        or ""
    )
    related_artists = (deezer_data or {}).get("related_artists") or []
    source = (
        "deezer" if deezer_data else
        "itunes" if itunes_data else
        "curated" if curated else
        "heuristic"
    )

    profile = {
        "name": (deezer_data or {}).get("name") or clean_name,
        "image_url": image_url,
        "genres": genres[:4],
        "vibe": vibe,
        "bpm": bpm,
        "language": language,
        "related_artists": related_artists[:8],
        "source": source,
        "updated_at": time.time(),
    }

    try:
        db.set_dashboard_shelf_cache(cache_key, profile)
    except Exception:
        pass

    return profile


def profile_artists_batch(
    artist_names: list[str],
    max_workers: int = 4,
) -> dict[str, dict[str, Any]]:
    """Profiles multiple artists concurrently with bounded workers."""
    cleaned = taste_seeds.normalize_artist_list(artist_names)
    if not cleaned:
        return {}

    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(cleaned))) as pool:
        futures = {pool.submit(profile_artist, name): name for name in cleaned}
        for fut in as_completed(futures, timeout=10):
            orig_name = futures[fut]
            try:
                results[orig_name] = fut.result()
            except Exception:
                results[orig_name] = {
                    "name": orig_name,
                    "image_url": "",
                    "genres": ["Pop"],
                    "vibe": [0.0, 0.0],
                    "bpm": 100.0,
                    "language": detect_language_scene(orig_name),
                    "related_artists": [],
                    "source": "fallback",
                    "updated_at": time.time(),
                }
    return results


def search_live_artists(query: str, limit: int = 8) -> list[dict[str, str]]:
    """
    Lightweight live artist search for the onboarding picker.
    Returns compact [{name, image_url, genre}] (no heavy payloads).
    """
    q = " ".join((query or "").split()).strip()
    if len(q) < 2:
        return []
    try:
        r = requests.get(
            "https://api.deezer.com/search/artist",
            params={"q": q, "limit": min(10, limit)},
            timeout=_HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return []
        out: list[dict[str, str]] = []
        for item in (r.json().get("data") or [])[:limit]:
            name = (item.get("name") or "").strip()
            if not name:
                continue
            out.append({
                "name": name,
                "image_url": item.get("picture_medium") or item.get("picture") or "",
                "genre": detect_language_scene(name),
            })
        return out
    except Exception:
        return []
