"""Last.fm scrobbling and Now Playing Blueprint."""

import logging
import time

from flask import Blueprint, jsonify, request

import db_store as db
import lastfm_service as lastfm
from blueprints.utils import safe_int

logger = logging.getLogger("linus.lastfm")
lastfm_bp = Blueprint("lastfm", __name__)


@lastfm_bp.get("/api/lastfm/status")
def lastfm_status():
    """Returns Last.fm integration status and stored user session."""
    status = lastfm.get_status()
    try:
        session_key = db.get_app_state("lastfm_session_key") or ""
        username = db.get_app_state("lastfm_username") or ""
        status["connected"] = bool(session_key)
        status["username"] = username
    except Exception as exc:  # noqa: BLE001 — degrade gracefully when DB state is unavailable
        logger.debug("Failed to read Last.fm session state: %s", exc)
        status["connected"] = False
        status["username"] = ""
    return jsonify(status)


@lastfm_bp.get("/api/lastfm/auth-url")
def lastfm_auth_url():
    """Step 1: Returns Last.fm auth URL for user authorization."""
    return jsonify(lastfm.get_auth_url())


@lastfm_bp.post("/api/lastfm/connect")
def lastfm_connect():
    """Step 2: Exchange token for session key after authorization."""
    data = request.get_json(silent=True) or {}
    token = (data.get("token") or "").strip()
    if not token:
        return jsonify({"error": "token is required"}), 400
    result = lastfm.get_session(token)
    if result.get("error"):
        return jsonify(result), 400
    try:
        db.set_app_state("lastfm_session_key", result["session_key"])
        db.set_app_state("lastfm_username", result.get("username", ""))
    except Exception as exc:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"error": f"Could not save session: {exc}"}), 500
    return jsonify({"success": True, "username": result.get("username", "")})


@lastfm_bp.post("/api/lastfm/disconnect")
def lastfm_disconnect():
    """Disconnect Last.fm account."""
    try:
        db.set_app_state("lastfm_session_key", "")
        db.set_app_state("lastfm_username", "")
    except Exception as exc:  # noqa: BLE001 — best-effort session clear
        logger.warning("Failed to clear Last.fm session: %s", exc)
    return jsonify({"success": True})


@lastfm_bp.post("/api/lastfm/scrobble")
def lastfm_scrobble():
    """Scrobble a completed or 50%-played track."""
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    artist = (data.get("artist") or "").strip()
    album = (data.get("album") or "").strip()
    duration = safe_int(data.get("duration", 0), default=0, min_val=0)
    timestamp = safe_int(data.get("timestamp") or time.time(), default=int(time.time()), min_val=0)

    if not title or not artist:
        return jsonify({"error": "title and artist are required"}), 400

    session_key = db.get_app_state("lastfm_session_key") or ""
    result = lastfm.scrobble(title, artist, album, timestamp, session_key, duration)
    if result.get("error"):
        return jsonify(result), 400
    return jsonify(result)


@lastfm_bp.post("/api/lastfm/now-playing")
def lastfm_now_playing():
    """Update Now Playing track on Last.fm."""
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    artist = (data.get("artist") or "").strip()
    album = (data.get("album") or "").strip()
    duration = safe_int(data.get("duration", 0), default=0, min_val=0)

    if not title or not artist:
        return jsonify({"error": "title and artist are required"}), 400

    session_key = db.get_app_state("lastfm_session_key") or ""
    result = lastfm.update_now_playing(title, artist, album, session_key, duration)
    if result.get("error"):
        return jsonify(result), 400
    return jsonify(result)
