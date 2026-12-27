"""First-launch singer onboarding & taste seed Blueprint."""

import logging

from flask import Blueprint, jsonify, request

import frequency_matcher as freq_matcher
import taste_seeds_service as taste_seeds
from library_service import scan_library

logger = logging.getLogger("linus.onboarding")
onboarding_bp = Blueprint("onboarding", __name__)


@onboarding_bp.get("/api/onboarding/status")
def api_onboarding_status():
    """Returns whether first-launch artist onboarding is needed and current seed profile."""
    try:
        profile = taste_seeds.get_taste_seeds()
        return jsonify({
            "status": "success",
            "needs_onboarding": taste_seeds.is_onboarding_needed(),
            "onboarded": profile.get("onboarded", False),
            "skipped": profile.get("skipped", False),
            "seed_artists": profile.get("seed_artists", []),
        })
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({
            "status": "error",
            "needs_onboarding": False,
            "seed_artists": [],
            "error": str(e),
        }), 500


@onboarding_bp.get("/api/onboarding/artists")
def api_onboarding_artists():
    """Returns curated starter singers for onboarding, filterable by query and category."""
    query = request.args.get("q", "")
    category = request.args.get("category", "")
    try:
        data = taste_seeds.list_onboarding_artists(query=query, category=category)
        return jsonify({"status": "success", **data})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "categories": ["All"], "artists": [], "error": str(e)}), 500


@onboarding_bp.get("/api/onboarding/artist-search")
def api_onboarding_artist_search():
    """Lightweight live artist search (compact name, image_url, genre)."""
    query = request.args.get("q", "")
    try:
        import artist_profiler
        results = artist_profiler.search_live_artists(query=query, limit=8)
        return jsonify({"status": "success", "artists": results})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "artists": [], "error": str(e)}), 500


@onboarding_bp.post("/api/onboarding/seeds")
def api_onboarding_save_seeds():
    """Saves selected seed singers (or skipped flag) and warms frequency-matched shelves."""
    body = request.get_json(silent=True) or {}
    artists = body.get("artists")
    skipped = bool(body.get("skipped", False))

    if artists is not None and not isinstance(artists, list):
        return jsonify({"status": "error", "error": "artists must be a list"}), 400

    cleaned = taste_seeds.normalize_artist_list(artists)
    if not skipped and len(cleaned) == 0:
        return jsonify({"status": "error", "error": "Select at least 1 singer or pass skipped=true"}), 400

    try:
        profile = taste_seeds.save_taste_seeds(artists=cleaned, skipped=skipped)
        warmed_count = 0
        if cleaned:
            try:
                local_tracks = scan_library()
                warmed = freq_matcher.discover_frequency_matched_tracks(
                    seed_artists=cleaned,
                    count=15,
                    local_tracks=local_tracks,
                    force_refresh=True,
                )
                warmed_count = len(warmed)
                freq_matcher.discover_new_artists_tracks(
                    seed_artists=cleaned,
                    count=12,
                    local_tracks=local_tracks,
                    force_refresh=True,
                )
            except Exception as warm_err:  # noqa: BLE001 — non-fatal background warm-up
                logger.warning("Frequency warm-up skipped/failed: %s", warm_err)
        return jsonify({
            "status": "success",
            "needs_onboarding": False,
            "warmed_count": warmed_count,
            "profile": profile,
        })
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500
