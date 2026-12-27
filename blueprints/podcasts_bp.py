"""Podcast & audio show RSS feed Blueprint."""

from flask import Blueprint, jsonify, request

import podcast_service as pod_svc
from blueprints.utils import safe_float

podcasts_bp = Blueprint("podcasts", __name__)


@podcasts_bp.get("/api/podcasts")
def api_get_podcasts():
    """Returns list of all subscribed podcasts."""
    try:
        podcasts = pod_svc.get_subscribed_podcasts()
        return jsonify({"status": "success", "count": len(podcasts), "podcasts": podcasts})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON error
        return jsonify({"status": "error", "error": str(e)}), 500


@podcasts_bp.post("/api/podcast/subscribe")
def api_podcast_subscribe():
    """Subscribes to an RSS feed URL, parses metadata and indexes episodes."""
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    if not url:
        return jsonify({"status": "error", "message": "Feed URL is required."}), 400

    try:
        podcast = pod_svc.subscribe_podcast(url)
        return jsonify({"status": "success", "podcast": podcast})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON error
        return jsonify({"status": "error", "message": f"Could not parse feed: {e}"}), 400


@podcasts_bp.get("/api/podcast/<podcast_id>")
def api_get_podcast_details(podcast_id):
    """Returns podcast details and its episodes with saved playback positions."""
    try:
        pod = pod_svc.get_podcast_details(podcast_id)
        if not pod:
            return jsonify({"status": "error", "message": "Podcast not found."}), 404
        return jsonify({"status": "success", "podcast": pod})
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON error
        return jsonify({"status": "error", "error": str(e)}), 500


@podcasts_bp.post("/api/podcast/unsubscribe/<podcast_id>")
def api_podcast_unsubscribe(podcast_id):
    """Removes a podcast subscription."""
    ok = pod_svc.unsubscribe_podcast(podcast_id)
    if ok:
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "Could not unsubscribe."}), 500


@podcasts_bp.post("/api/podcast/episode/position")
def api_podcast_save_position():
    """Saves playback position / completion state for an episode."""
    body = request.get_json(silent=True) or {}
    ep_id = (body.get("episode_id") or "").strip()
    pos = safe_float(body.get("position", 0.0), default=0.0, min_val=0.0)
    played = bool(body.get("is_played", False))

    if not ep_id:
        return jsonify({"status": "error", "message": "episode_id is required."}), 400

    ok = pod_svc.save_episode_position(ep_id, pos, played)
    return jsonify({"status": "success" if ok else "error"})
