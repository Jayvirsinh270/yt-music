"""Daily and random musical reflection quote endpoints."""

from flask import Blueprint, jsonify, request

import quotes_store as quotes

quotes_bp = Blueprint("quotes", __name__)


@quotes_bp.get("/api/quote/random")
def api_quote_random():
    sync = request.args.get("sync", "false").lower() == "true"
    if sync:
        return jsonify(quotes.fetch_remote_quote_safe())
    return jsonify(quotes.get_random_quote())


@quotes_bp.get("/api/quote/daily")
def api_quote_daily():
    return jsonify(quotes.get_daily_quote())
