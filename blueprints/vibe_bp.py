"""2D Vibe Compass, mood sorting & BPM estimation Blueprint."""

from flask import Blueprint, jsonify, request

import recommendation_engine as rec
from blueprints.utils import safe_float, safe_int

vibe_bp = Blueprint("vibe", __name__)


@vibe_bp.get("/api/vibe/tracks")
def api_vibe_tracks():
    """Returns the top N tracks closest to mood coordinate (x=Valence, y=Energy)."""
    try:
        x = safe_float(request.args.get("x", "0.0"), default=0.0, min_val=-1.0, max_val=1.0)
        y = safe_float(request.args.get("y", "0.0"), default=0.0, min_val=-1.0, max_val=1.0)
        limit = safe_int(request.args.get("limit", "15"), default=15, min_val=1, max_val=50)

        tracks = rec.get_vibe_recommended_tracks(target_x=x, target_y=y, limit=limit)
        quadrant = rec.get_quadrant_info(x, y)
        return jsonify({
            "status": "success",
            "x": x,
            "y": y,
            "quadrant": quadrant,
            "tracks": tracks,
        })
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500


@vibe_bp.post("/api/vibe/sort-queue")
def api_vibe_sort_queue():
    """Re-ranks candidate tracks by distance to mood coordinate (x, y)."""
    try:
        body = request.get_json(silent=True) or {}
        x = safe_float(body.get("x", 0.0), default=0.0, min_val=-1.0, max_val=1.0)
        y = safe_float(body.get("y", 0.0), default=0.0, min_val=-1.0, max_val=1.0)
        tracks = body.get("tracks", [])

        sorted_tracks = rec.sort_tracks_by_vibe(tracks=tracks, target_x=x, target_y=y)
        quadrant = rec.get_quadrant_info(x, y)
        return jsonify({
            "status": "success",
            "x": x,
            "y": y,
            "quadrant": quadrant,
            "tracks": sorted_tracks,
        })
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500


@vibe_bp.get("/api/track/bpm")
def api_track_bpm():
    """Returns estimated or looked up BPM for a track given title, artist, genre."""
    try:
        title = request.args.get("title", "")
        artist = request.args.get("artist", "")
        genre = request.args.get("genre", "")
        bpm = rec.estimate_track_bpm(title=title, artist=artist, genre=genre)
        return jsonify({
            "status": "success",
            "bpm": bpm,
            "title": title,
            "artist": artist,
            "genre": genre,
        })
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500
