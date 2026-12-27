"""Artist and album discography Blueprint."""

from flask import Blueprint, jsonify

import artist_album_service as artist_svc

artists_bp = Blueprint("artists", __name__)


@artists_bp.get("/api/artists")
def api_get_artists():
    """Returns directory of all artists with track and album counts."""
    try:
        artists = artist_svc.get_all_artists()
        return jsonify({"status": "success", "count": len(artists), "artists": artists})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500


@artists_bp.get("/api/artist/<path:artist_name>")
def api_get_artist_profile(artist_name):
    """Returns full artist profile including discography and top tracks."""
    try:
        profile = artist_svc.get_artist_profile(artist_name)
        if not profile:
            return jsonify({"status": "error", "message": "Artist not found"}), 404
        return jsonify({"status": "success", "artist": profile})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500


@artists_bp.get("/api/albums")
def api_get_albums():
    """Returns directory of all albums with artwork and track counts."""
    try:
        albums = artist_svc.get_all_albums()
        return jsonify({"status": "success", "count": len(albums), "albums": albums})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500


@artists_bp.get("/api/album/<path:album_name>")
def api_get_album_details(album_name):
    """Returns full album details including tracklist."""
    try:
        album = artist_svc.get_album_details(album_name)
        if not album:
            return jsonify({"status": "error", "message": "Album not found"}), 404
        return jsonify({"status": "success", "album": album})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500
