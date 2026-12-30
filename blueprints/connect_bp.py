"""Linus Connect cross-device state sync & remote control Blueprint (SQLite + SSE)."""

import json

from flask import Blueprint, Response, jsonify, request, stream_with_context

import connect_service as connect
import shutdown
from blueprints.utils import safe_int

connect_bp = Blueprint("connect", __name__)


@connect_bp.get("/api/connect/devices")
def connect_get_devices():
    """Returns list of active connected devices (presence TTL 60s)."""
    return jsonify({"devices": connect.get_active_devices()})


@connect_bp.post("/api/connect/heartbeat")
def connect_heartbeat():
    """Device presence ping. Registers device_id, name, and player capability."""
    data = request.get_json(silent=True) or {}
    device_id = data.get("device_id") or ""
    name = data.get("name") or ""
    device_type = data.get("type") or "web"
    is_active = bool(data.get("is_active_player", False))
    ip = request.remote_addr or ""

    dev = connect.register_heartbeat(
        device_id=device_id,
        name=name,
        device_type=device_type,
        is_active_player=is_active,
        ip_addr=ip,
    )
    return jsonify({"success": True, "device": dev})


@connect_bp.get("/api/connect/state")
def connect_get_state():
    """Returns the current authoritative playback state and active player."""
    return jsonify(connect.get_playback_state())


@connect_bp.post("/api/connect/state")
def connect_update_state():
    """Active player broadcasts its playback state (track, position, volume, play state)."""
    data = request.get_json(silent=True) or {}
    device_id = data.get("device_id") or ""
    if not device_id:
        return jsonify({"error": "device_id is required"}), 400

    state = connect.update_playback_state(device_id, data)
    return jsonify({"success": True, "state": state})


@connect_bp.post("/api/connect/command")
def connect_send_command():
    """Sends playback control command (play/pause/next/prev/seek/volume) to target player device."""
    data = request.get_json(silent=True) or {}
    source_id = data.get("source_device_id") or ""
    target_id = data.get("target_device_id")
    action = data.get("action") or ""
    payload = data.get("payload") or {}

    if not action:
        return jsonify({"error": "action is required"}), 400

    res = connect.send_command(source_id, target_id, action, payload)
    return jsonify(res)


@connect_bp.get("/api/connect/poll")
def connect_poll():
    """Device polls for incoming remote commands directed to it."""
    device_id = request.args.get("device_id", "").strip()
    ack_cmd = request.args.get("ack_cmd_id", "").strip() or None
    if not device_id:
        return jsonify({"error": "device_id query param is required"}), 400

    connect.register_heartbeat(device_id, ip_addr=request.remote_addr or "")

    cmds = connect.get_pending_commands(device_id, ack_cmd)
    cur_state = connect.get_playback_state()
    return jsonify({"commands": cmds, "state": cur_state})


@connect_bp.get("/api/connect/stream")
def connect_stream():
    """Server-Sent Events (SSE) push stream for real-time cross-device sync."""
    device_id = request.args.get("device_id", "").strip()
    if not device_id:
        return jsonify({"error": "device_id query param is required"}), 400

    # Rotate long-lived SSE streams periodically (~30s default) so idle or zombie tabs
    # never pin WSGI worker threads indefinitely; EventSource reconnects automatically.
    raw_max = safe_int(request.args.get("max_cycles", 60), default=60, min_val=0, max_val=1000)
    max_cycles = raw_max if raw_max > 0 else 60

    def _event_stream():
        last_seq = -1
        cycles = 0
        connect.register_heartbeat(device_id, ip_addr=request.remote_addr or "")
        yield "retry: 1000\n\n"
        while not shutdown.is_shutting_down():
            cur_state = connect.get_playback_state()
            cmds = connect.get_pending_commands(device_id)
            seq = cur_state.get("seq", 0)
            if seq != last_seq or cmds:
                payload = {"commands": cmds, "state": cur_state}
                yield f"data: {json.dumps(payload)}\n\n"
                last_seq = seq
            elif cycles % 15 == 0:
                yield ": keepalive\n\n"
            cycles += 1
            if cycles >= max_cycles:
                break
            if shutdown.SHUTDOWN_EVENT.wait(0.5):
                break

    return Response(
        stream_with_context(_event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
