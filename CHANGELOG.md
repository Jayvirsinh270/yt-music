# Changelog

All notable changes to **Linus Music Player** are documented in this file.

## [v2.0.0] — 2026-12-27

### Added
- **Eclipse Fullscreen Visualizer Mode** with synchronized ambient lighting and RD throttling updates.
- **Unified Settings & Integrations Modal (`Ctrl + ,` / `?`)** featuring:
  - In-app **Last.fm Scrobbling** connection flow (replaces browser `alert()` / `prompt()` dialogs).
  - **Discord Rich Presence** live status and toggle.
  - **Rendering Performance Mode** switcher (`Auto` / `High` / `Eco`).
  - **Stream Cache** usage readout and one-click Clear Cache.
  - **Keyboard Shortcuts** cheat sheet and quick workspace links.
- **Real-Time Linus Connect (SQLite WAL + SSE):** Replaced in-memory module globals with persistent SQLite tables and added `GET /api/connect/stream` Server-Sent Events push with automatic polling fallback.
- **Modular Flask Blueprints (`blueprints/`):** Extracted 11 cohesive Blueprints (`pages`, `quotes`, `discord`, `lastfm`, `connect`, `smart_playlists`, `artists`, `podcasts`, `stats`, `vibe`, `onboarding`) and unified `APP_VERSION = "2.0.0"`.
- **Conditional Caching & Frontend Speed:** Added `ETag` / `304 Not Modified` on `/api/library`, `defer` on all 23 desktop scripts, `content-visibility: auto` on large lists, and complete `sw.js` precache coverage (34 static assets).
- **Accessibility & UX Upgrades:** Restored mobile pinch-to-zoom, added skip link + `#main-content` landmark + `#sr-announcer` live region, full keyboard navigation on topbar search, merged duplicate Crossfade / Auto-DJ into a single `Transition & Auto-DJ` control, `11px` type floor, `tabular-nums`, and scoped mobile text selection.
- **Automated Quality & CI:** Added `tests/test_security_hardening.py`, `tests/test_app_smoke.py`, frontend `node --check` CI job, and Ruff lint check.

### Security
- Fixed `/api/download` domain suffix allow-list bypass by enforcing exact hostname checks.
- Restricted `/api/wallpaper/fetch-url` to raster image MIME types (`jpeg`/`png`/`webp`/`gif`/`avif`), rejecting HTML and SVG, and added `X-Content-Type-Options: nosniff`.
- Added magic-byte validation for `/api/wallpaper/upload` and collision-safe extensions/filenames for DJ mix recordings.
- Restricted initial unauthenticated `POST /api/auth/set-pin` to loopback or `LINUS_SETUP_TOKEN`; added optional `LINUS_COOKIE_SECURE` flag and bounded login rate-limiter eviction.
- Added global security response headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`) and JSON error handlers for `/api/*` and `/media/*`.
- Streamed podcast RSS responses with a 5 MB byte cap and scanned the full capped payload for unsafe `DOCTYPE` / `ENTITY` declarations.

### Changed / Production
- **Docker:** Switched to non-root `USER linus`, removed unused `ffmpeg` from builder stage, added `gunicorn` (`--workers 1 --threads 8`), and made `.env` optional in `docker-compose.yml`.
- **Desktop Server:** `main.py` now supports `--no-browser`, auto-skips browser launch in headless/Docker environments, and prefers `waitress` when installed (otherwise threaded Flask).
- **IPv4 Workaround:** Scoped `urllib3` IPv4 forcing to Windows by default (configurable via `LINUS_FORCE_IPV4=1|0`).
- **Mobile Companion:** Bumped `mobile/pubspec.yaml` to `2.0.0+2` to match the release tag.
- **Repo Hygiene:** Ignored user-uploaded `static/wallpapers/custom_wallpaper.*`, removed empty placeholder CSS files (`video.css`, `responsive.css`, `queue.css`), aligned `manifest.json` theme colors, and fixed broken README screenshot links.

### Fixed
- Fixed YouTube search radio queue generation in Explore (discovery) mode and isolated global RD throttle state in tests.
- Fixed `?view=` deep-link / PWA manifest shortcut routing and `history.replaceState` sync.
- Fixed uncaught `ValueError` 500s on numeric query/body parameters via shared `safe_int` / `safe_float` helpers.
- Fixed all 28 Ruff lint findings across Blueprints and new test modules.

### Upgrade Notes (Breaking / Behavior Changes)
- **Docker non-root user (`linus`):** Existing host bind-mounted directories/files (`downloads/`, `stream_cache/`, `lyrics_cache/`, `linus.db`) previously created as `root` may need write permissions adjusted (`chown`) for the container user.
- **Initial PIN setup on LAN / Docker:** If no passcode is configured yet, remote calls to `POST /api/auth/set-pin` now require either `localhost` access or a matching `LINUS_SETUP_TOKEN` environment variable.
