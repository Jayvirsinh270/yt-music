"""Weekly rewind & daily listening streak analytics Blueprint."""

from flask import Blueprint, jsonify, request

import recommendation_engine as rec
from blueprints.utils import safe_int

stats_bp = Blueprint("stats", __name__)


@stats_bp.get("/api/rewind/weekly")
def api_rewind_weekly():
    """Returns weekly sound rewind and listening persona analysis."""
    try:
        force = request.args.get("refresh", "0") in ("1", "true")
        result = rec.compute_weekly_sound_rewind(force_refresh=force)
        return jsonify(result)
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500


@stats_bp.get("/api/user/streak-heatmap")
def api_user_streak_heatmap():
    """Returns daily listening streak metrics and calendar activity heatmap grid."""
    try:
        days = safe_int(request.args.get("days", "84"), default=84, min_val=14, max_val=365)
        result = rec.compute_streak_heatmap(days_window=days)
        return jsonify(result)
    except Exception as e:  # noqa: BLE001 — HTTP boundary returns JSON 500
        return jsonify({"status": "error", "error": str(e)}), 500
