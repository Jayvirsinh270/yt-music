"""
connect_service.py — Linus Connect Protocol & Cross-Device State Hub

Multi-worker safe cross-device synchronization and remote-control backed by
SQLite (WAL mode) with Server-Sent Events (SSE) push support:
  - Device discovery and presence tracking (60s heartbeat TTL)
  - Authoritative playback state synchronization (now playing, progress, volume)
  - Remote command dispatch (play, pause, next, prev, seek, volume, set_track)
  - Survives server restarts & works across multiple WSGI worker processes
"""

import json
import logging
import threading
import time
import uuid
from typing import Any, Optional

import db_store as db

logger = logging.getLogger("linus.connect")

_LOCK = threading.RLock()
_DEVICE_TTL_SECONDS = 60.0
_MAX_PENDING_COMMANDS = 20
_SCHEMA_READY = False

_DEFAULT_STATE: dict[str, Any] = {
    "device_id": None,
    "device_name": "No device active",
    "track": None,
    "is_playing": False,
    "position": 0.0,
    "duration": 0.0,
    "volume": 1.0,
    "queue_count": 0,
    "updated_at": 0.0,
    "seq": 0,
}


def _ensure_tables():
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _LOCK:
        if _SCHEMA_READY:
            return
        conn = db.get_db()
        with conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS connect_devices (
                    device_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    type TEXT NOT NULL DEFAULT 'web',
                    is_active_player INTEGER NOT NULL DEFAULT 0,
                    ip_addr TEXT NOT NULL DEFAULT '',
                    last_seen REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS connect_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    payload TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS connect_commands (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cmd_id TEXT UNIQUE NOT NULL,
                    source_device_id TEXT NOT NULL,
                    target_device_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    timestamp REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_connect_cmds_target
                    ON connect_commands (target_device_id, id);
            """)
            cur = conn.execute("SELECT COUNT(*) FROM connect_state WHERE id = 1")
            if cur.fetchone()[0] == 0:
                conn.execute(
                    "INSERT INTO connect_state (id, payload) VALUES (1, ?)",
                    (json.dumps(_DEFAULT_STATE),),
                )
        _SCHEMA_READY = True


def _load_state_row(conn) -> dict[str, Any]:
    row = conn.execute("SELECT payload FROM connect_state WHERE id = 1").fetchone()
    if not row:
        return dict(_DEFAULT_STATE)
    try:
        parsed = json.loads(row[0])
        merged = dict(_DEFAULT_STATE)
        merged.update(parsed)
        return merged
    except Exception as exc:
        logger.debug("Corrupt connect_state JSON, resetting: %s", exc)
        return dict(_DEFAULT_STATE)


def _save_state_row(conn, state: dict[str, Any]):
    conn.execute(
        "INSERT OR REPLACE INTO connect_state (id, payload) VALUES (1, ?)",
        (json.dumps(state),),
    )


def reset_state():
    """Clears all Connect devices, state, and pending commands (useful in tests)."""
    _ensure_tables()
    with _LOCK:
        conn = db.get_db()
        with conn:
            conn.execute("DELETE FROM connect_devices")
            conn.execute("DELETE FROM connect_commands")
            _save_state_row(conn, dict(_DEFAULT_STATE))


def _prune_expired_devices(conn=None):
    """Removes devices that haven't sent a heartbeat within _DEVICE_TTL_SECONDS."""
    _ensure_tables()
    own_tx = conn is None
    if conn is None:
        conn = db.get_db()
    cutoff = time.time() - _DEVICE_TTL_SECONDS
    expired_rows = conn.execute(
        "SELECT device_id FROM connect_devices WHERE last_seen < ?",
        (cutoff,),
    ).fetchall()
    expired = {r[0] for r in expired_rows}
    if not expired:
        return

    def _apply():
        placeholders = ",".join("?" for _ in expired)
        params = tuple(expired)
        conn.execute(f"DELETE FROM connect_devices WHERE device_id IN ({placeholders})", params)
        conn.execute(f"DELETE FROM connect_commands WHERE target_device_id IN ({placeholders})", params)
        st = _load_state_row(conn)
        if st.get("device_id") in expired:
            st["device_id"] = None
            st["device_name"] = "No device active"
            _save_state_row(conn, st)

    if own_tx:
        with conn:
            _apply()
    else:
        _apply()


def register_heartbeat(
    device_id: str,
    name: str = "",
    device_type: str = "web",
    is_active_player: bool = False,
    ip_addr: str = "",
) -> dict[str, Any]:
    """Registers or updates a device's heartbeat and presence."""
    _ensure_tables()
    if not device_id:
        device_id = str(uuid.uuid4())

    now = time.time()
    with _LOCK:
        conn = db.get_db()
        with conn:
            _prune_expired_devices(conn)
            existing = conn.execute(
                "SELECT name, type, is_active_player, ip_addr FROM connect_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            clean_name = name.strip() if name else ""
            if not clean_name:
                clean_name = (
                    existing[0]
                    if existing
                    else ("Mobile Device" if device_type == "mobile" else "Web Player")
                )
            eff_type = device_type or (existing[1] if existing else "web")
            eff_active = bool(is_active_player) if (name or not existing or is_active_player) else bool(existing[2])
            eff_ip = ip_addr or (existing[3] if existing else "")

            conn.execute(
                """
                INSERT OR REPLACE INTO connect_devices
                    (device_id, name, type, is_active_player, ip_addr, last_seen)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (device_id, clean_name, eff_type, int(eff_active), eff_ip, now),
            )
        return {
            "device_id": device_id,
            "name": clean_name,
            "type": eff_type,
            "is_active_player": eff_active,
            "ip_addr": eff_ip,
            "last_seen": now,
        }


def get_active_devices() -> list[dict[str, Any]]:
    """Returns a list of all currently active connected devices."""
    _ensure_tables()
    with _LOCK:
        conn = db.get_db()
        with conn:
            _prune_expired_devices(conn)
        rows = conn.execute(
            "SELECT device_id, name, type, is_active_player, ip_addr, last_seen FROM connect_devices ORDER BY last_seen DESC"
        ).fetchall()
        return [
            {
                "device_id": r[0],
                "name": r[1],
                "type": r[2],
                "is_active_player": bool(r[3]),
                "ip_addr": r[4],
                "last_seen": r[5],
            }
            for r in rows
        ]


def update_playback_state(device_id: str, state_data: dict[str, Any]) -> dict[str, Any]:
    """Updates the global authoritative playback state from an active player device."""
    _ensure_tables()
    now = time.time()
    with _LOCK:
        conn = db.get_db()
        with conn:
            row = conn.execute("SELECT name FROM connect_devices WHERE device_id = ?", (device_id,)).fetchone()
            device_name = row[0] if row else "Remote Device"
            conn.execute(
                "UPDATE connect_devices SET is_active_player = CASE WHEN device_id = ? THEN 1 ELSE 0 END",
                (device_id,),
            )

            st = _load_state_row(conn)
            st["device_id"] = device_id
            st["device_name"] = device_name
            st["seq"] = int(st.get("seq", 0)) + 1
            st["updated_at"] = now

            if "track" in state_data:
                st["track"] = state_data["track"]
            if "is_playing" in state_data:
                st["is_playing"] = bool(state_data["is_playing"])
            if "position" in state_data:
                st["position"] = float(state_data["position"] or 0.0)
            if "duration" in state_data:
                st["duration"] = float(state_data["duration"] or 0.0)
            if "volume" in state_data:
                st["volume"] = float(state_data["volume"] if state_data["volume"] is not None else 1.0)
            if "queue_count" in state_data:
                st["queue_count"] = int(state_data["queue_count"] or 0)

            _save_state_row(conn, st)
            return dict(st)


def get_playback_state() -> dict[str, Any]:
    """Returns the current playback state and estimated current play position."""
    _ensure_tables()
    with _LOCK:
        st = _load_state_row(db.get_db())
        if st.get("is_playing") and st.get("updated_at") and st.get("duration", 0) > 0:
            elapsed = max(0.0, time.time() - st["updated_at"])
            st["estimated_position"] = min(st["duration"], st["position"] + elapsed)
        else:
            st["estimated_position"] = st.get("position", 0.0)
        return st


def send_command(
    source_device_id: str,
    target_device_id: Optional[str],
    action: str,
    payload: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Sends a playback control command to a target device (or the active player if omitted)."""
    _ensure_tables()
    with _LOCK:
        conn = db.get_db()
        with conn:
            _prune_expired_devices(conn)
            if not target_device_id:
                st = _load_state_row(conn)
                target_device_id = st.get("device_id")
                if not target_device_id:
                    row = conn.execute(
                        "SELECT device_id FROM connect_devices WHERE device_id != ? ORDER BY last_seen DESC LIMIT 1",
                        (source_device_id,),
                    ).fetchone()
                    if row:
                        target_device_id = row[0]

            if not target_device_id:
                return {"success": False, "error": "No active playback device found."}

            cmd_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO connect_commands
                    (cmd_id, source_device_id, target_device_id, action, payload, timestamp)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cmd_id, source_device_id, target_device_id, action, json.dumps(payload or {}), time.time()),
            )
            # Cap queue to most recent _MAX_PENDING_COMMANDS per target device
            conn.execute(
                """
                DELETE FROM connect_commands
                WHERE target_device_id = ?
                  AND id NOT IN (
                      SELECT id FROM connect_commands
                      WHERE target_device_id = ?
                      ORDER BY id DESC
                      LIMIT ?
                  )
                """,
                (target_device_id, target_device_id, _MAX_PENDING_COMMANDS),
            )
            return {"success": True, "cmd_id": cmd_id, "target_device_id": target_device_id}


def get_pending_commands(device_id: str, ack_cmd_id: Optional[str] = None) -> list[dict[str, Any]]:
    """Retrieves and clears pending commands for a specific device."""
    _ensure_tables()
    with _LOCK:
        conn = db.get_db()
        with conn:
            rows = conn.execute(
                """
                SELECT id, cmd_id, source_device_id, target_device_id, action, payload, timestamp
                FROM connect_commands
                WHERE target_device_id = ?
                ORDER BY id ASC
                """,
                (device_id,),
            ).fetchall()
            if not rows:
                return []

            if ack_cmd_id:
                ack_row_id = None
                for r in rows:
                    if r[1] == ack_cmd_id:
                        ack_row_id = r[0]
                        break
                if ack_row_id is not None:
                    conn.execute(
                        "DELETE FROM connect_commands WHERE target_device_id = ? AND id <= ?",
                        (device_id, ack_row_id),
                    )
                    rows = [r for r in rows if r[0] > ack_row_id]
            else:
                conn.execute("DELETE FROM connect_commands WHERE target_device_id = ?", (device_id,))

            out = []
            for r in rows:
                try:
                    parsed_payload = json.loads(r[5])
                except Exception:
                    parsed_payload = {}
                out.append({
                    "cmd_id": r[1],
                    "source_device_id": r[2],
                    "target_device_id": r[3],
                    "action": r[4],
                    "payload": parsed_payload,
                    "timestamp": r[6],
                })
            return out
