"""Discord Rich Presence integration Blueprint."""

from flask import Blueprint, jsonify, request

import discord_rpc

discord_bp = Blueprint("discord", __name__)


@discord_bp.get("/api/discord-rpc/status")
def discord_rpc_status_route():
    """Returns Discord RPC enabled/connected status."""
    return jsonify(discord_rpc.rpc.get_status())


@discord_bp.post("/api/discord-rpc/toggle")
def discord_rpc_toggle_route():
    """Toggles Discord RPC integration enabled state."""
    body = request.get_json(silent=True) or {}
    enabled = body.get("enabled")
    if enabled is None:
        enabled = not discord_rpc.rpc.is_enabled
    discord_rpc.rpc.set_enabled(enabled)
    return jsonify(discord_rpc.rpc.get_status())


@discord_bp.post("/api/discord-rpc/update")
def discord_rpc_update_route():
    """Receives current playback status and updates Discord Rich Presence."""
    body = request.get_json(silent=True) or {}
    if not body:
        return jsonify({"error": "Missing payload"}), 400

    available = discord_rpc.rpc.ensure_connected()
    if available:
        discord_rpc.rpc.update_activity(
            title=body.get("title", ""),
            artist=body.get("artist", ""),
            album=body.get("album", ""),
            duration=body.get("duration", 0.0),
            current_time=body.get("current_time", 0.0),
            is_playing=body.get("is_playing", True),
            artwork_url=body.get("artwork_url", ""),
            source_url=body.get("source_url", ""),
        )
    return jsonify({
        "status": "updated" if available else "unavailable",
        "connected": bool(available),
    })


@discord_bp.post("/api/discord-rpc/clear")
def discord_rpc_clear_route():
    """Clears active Discord Rich Presence."""
    discord_rpc.rpc.clear_activity()
    return jsonify({"status": "cleared"})
