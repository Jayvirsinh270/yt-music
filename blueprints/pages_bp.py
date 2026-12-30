"""Page routes, service worker, and health check Blueprint."""

import time
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request, send_file

from blueprints import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent

pages_bp = Blueprint("pages", __name__)


@pages_bp.get("/")
def home():
    view_param = request.args.get("view")
    if view_param == "mobile":
        return render_template("mobile.html")
    if view_param == "desktop":
        return render_template("index.html")

    user_agent = request.headers.get("User-Agent", "").lower()
    is_mobile = any(m in user_agent for m in ["iphone", "android", "mobile", "ipod", "windows phone"])
    if is_mobile:
        return render_template("mobile.html")

    return render_template("index.html")


@pages_bp.get("/mobile")
@pages_bp.get("/m")
def mobile_view():
    return render_template("mobile.html")


@pages_bp.get("/sw.js")
def service_worker():
    """Serve the PWA service worker from root scope with no-cache so browsers always pick up updates."""
    resp = send_file(ROOT / "static" / "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@pages_bp.get("/favicon.ico")
def favicon():
    """Serve app icon for browsers requesting /favicon.ico to prevent 404 console errors."""
    return send_file(ROOT / "static" / "icons" / "icon-192.png", mimetype="image/png")


@pages_bp.get("/api/health")
def health_check():
    """Simple health check endpoint returning server status, version, and timestamp."""
    return jsonify({
        "status": "ok",
        "app": "Linus Music Player",
        "version": APP_VERSION,
        "timestamp": time.time(),
    })
