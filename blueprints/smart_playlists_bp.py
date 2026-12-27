"""Dynamic smart rule-based playlists Blueprint."""

from flask import Blueprint, jsonify

import smart_playlists

smart_playlists_bp = Blueprint("smart_playlists", __name__)


@smart_playlists_bp.get("/api/smart-playlists")
def get_smart_playlists_route():
    """Returns summary of all dynamic rule-based smart playlists."""
    try:
        playlists = smart_playlists.get_all_smart_playlists()
        return jsonify({"status": "success", "playlists": playlists})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500


@smart_playlists_bp.get("/api/smart-playlists/<playlist_id>")
def get_smart_playlist_tracks_route(playlist_id):
    """Returns tracks matching the specified smart playlist rule."""
    try:
        tracks = smart_playlists.get_smart_playlist_tracks(playlist_id)
        return jsonify({
            "status": "success",
            "playlist_id": playlist_id,
            "count": len(tracks),
            "tracks": tracks,
        })
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500
