"""End-to-end HTML integrity, static asset, Service Worker, and Blueprint smoke tests."""

import re
from collections import Counter
from pathlib import Path

import pytest

from web_app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.mark.parametrize("route", ["/", "/mobile"])
def test_no_duplicate_dom_ids_and_all_static_assets_exist(client, route):
    res = client.get(route)
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # Check static asset links BEFORE stripping <script> tags so deferred JS files are validated too
    refs = sorted(set(re.findall(r'(?:src|href)="(/static/[^"?#]+)', html)))
    assert len(refs) >= 3
    missing = [r for r in refs if not (ROOT / r.lstrip("/")).is_file()]
    assert not missing, f"Missing static assets referenced in {route}: {missing}"

    cleaned = re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)
    cleaned = re.sub(r"<script\b[^>]*>.*?</script>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    ids = re.findall(r'\bid="([^"]+)"', cleaned)
    dups = {k: v for k, v in Counter(ids).items() if v > 1}
    assert not dups, f"Duplicate DOM IDs on {route}: {dups}"


def test_service_worker_shell_urls_all_exist_and_cover_desktop_assets(client):
    sw_res = client.get("/sw.js")
    assert sw_res.status_code == 200
    sw_text = sw_res.get_data(as_text=True)

    block_match = re.search(r"const\s+SHELL_URLS\s*=\s*\[(.*?)\];", sw_text, flags=re.DOTALL)
    assert block_match, "SHELL_URLS array not found in sw.js"
    shell_urls = re.findall(r"'(/static/[^']+)'", block_match.group(1))
    assert len(shell_urls) >= 30
    missing = [u for u in shell_urls if not (ROOT / u.lstrip("/")).is_file()]
    assert not missing, f"Missing files listed in sw.js SHELL_URLS: {missing}"

    html = client.get("/").get_data(as_text=True)
    desktop_assets = sorted(set(re.findall(r"/static/[a-zA-Z0-9_\-]+\.(?:js|css)\b", html)))
    uncovered = [a for a in desktop_assets if a not in shell_urls]
    assert not uncovered, f"Desktop assets missing from sw.js: {uncovered}"


def test_all_core_blueprint_get_endpoints_and_safe_params(client):
    for url in (
        "/api/health",
        "/api/quote/daily",
        "/api/discord-rpc/status",
        "/api/lastfm/status",
        "/api/connect/devices",
        "/api/smart-playlists",
        "/api/artists",
        "/api/albums",
        "/api/podcasts",
        "/api/onboarding/status",
        "/api/onboarding/artists",
        "/api/rewind/weekly",
        "/api/user/streak-heatmap?days=not-a-number",
        "/api/vibe/tracks?x=bad&y=bad&limit=bad",
        "/api/track/bpm?title=test&artist=test",
    ):
        res = client.get(url)
        assert res.status_code == 200, f"{url} returned {res.status_code}"
        assert res.is_json, f"{url} did not return JSON"


def test_no_stale_browser_caching_headers_and_auto_versioning(client):
    for url in ("/", "/mobile", "/sw.js", "/static/app.js", "/static/styles.css"):
        res = client.get(url)
        assert res.status_code == 200
        cache_ctrl = res.headers.get("Cache-Control", "")
        assert "no-cache" in cache_ctrl, f"{url} missing no-cache header: {cache_ctrl}"

    sw_res = client.get("/sw.js")
    assert "no-store" in sw_res.headers.get("Cache-Control", "")
    sw_text = sw_res.get_data(as_text=True)
    assert "cache: 'no-cache'" in sw_text

    html = client.get("/").get_data(as_text=True)
    expected_mtime = int((ROOT / "static" / "app.js").stat().st_mtime)
    assert f"/static/app.js?v={expected_mtime}" in html
    assert "updateViaCache: 'none'" in html
    assert "linus_sw_reset_v8" in html
    assert "linus_sidebar_pinned" in html
    assert "deleteDatabase" not in html
    assert "linus-shell-v8" in sw_text


def test_closed_fullscreen_eclipse_cannot_intercept_clicks():
    styles_css = (ROOT / "static" / "styles.css").read_text(encoding="utf-8")
    eclipse_css = (ROOT / "static" / "eclipse.css").read_text(encoding="utf-8")
    eclipse_js = (ROOT / "static" / "eclipse.js").read_text(encoding="utf-8")

    fs_block = re.search(r"\.fs-player\s*\{([^}]*)\}", styles_css)
    assert fs_block and "visibility: hidden" in fs_block.group(1)
    assert "#fs-player:not(.open) #mode-eclipse" in eclipse_css

    # Every pointer-events: auto in eclipse.css must be scoped to #fs-player.open[data-mode="eclipse"]
    for match in re.finditer(r"([^{}]+)\{([^{}]*pointer-events:\s*auto[^{}]*)\}", eclipse_css):
        selector = match.group(1).strip()
        assert "#fs-player.open[data-mode=\"eclipse\"]" in selector, (
            f"Unscoped pointer-events: auto in eclipse.css: {selector}"
        )
    assert eclipse_js.count("if (!isEclipseActive()) return;") >= 3
