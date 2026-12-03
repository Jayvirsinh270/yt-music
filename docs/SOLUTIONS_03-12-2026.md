# Solutions & Engineering Design (`03-12-2026`)

> **Updated:** `03-12-2026`  
> **Companion Docs:** [`PROBLEMS_03-12-2026.md`](./PROBLEMS_03-12-2026.md) • [`FIX_LOGS_03-12-2026.md`](./FIX_LOGS_03-12-2026.md)

This document records the exact engineering solution implemented for each issue as fixes are completed one by one.

---

## `P0-01` Authentication Enforcement & Hardening
- **Modified Files:**
  - `auth_service.py`
  - `web_app.py`
  - `static/auth.js`
  - `templates/mobile.html`
  - `tests/test_auth.py`
- **Solution Implemented:**
  1. **Random Runtime Secret Key (`auth_service._get_secret_key`):** Replaced the hardcoded fallback secret with `LINUS_SECRET_KEY` -> SQLite `app_state.linus_secret_key` -> cryptographically random `secrets.token_hex(32)` persisted on first generation.
  2. **PBKDF2 Passcode Hashing (`auth_service._hash_passcode`, `verify_passcode`, `set_passcode`):** Passcodes saved via UI/API are hashed with `PBKDF2-HMAC-SHA256` (200,000 iterations, random 16-byte salt) while preserving backward compatibility for legacy plaintext entries and `LINUS_PASSCODE`. Session tokens bind to a SHA-256 fingerprint of the active passcode so changing the PIN invalidates all prior tokens, and tokens reject future timestamps (>60s skew) or expired (>30 days) timestamps.
  3. **Global Route Enforcement (`web_app._log_start_time`):** Added global `@app.before_request` authentication guard across `/api/*` and `/media/*` (exempting `/api/health`, `/api/auth/status`, `/api/auth/login`, `/api/auth/logout`).
  4. **Cookie Hardening & Brute-Force Throttling (`web_app.py`, `static/auth.js`):** Set `httponly=True, samesite="Lax"` on `linus_auth_token`, added per-IP login failure rate limiting (10 attempts / 60s -> HTTP 429), removed `localStorage` token persistence in `auth.js`, and wired `auth.css`, `modals/auth_modal.html`, and `auth.js` into `templates/mobile.html`.

---

## `P0-02` & `P0-03` Path Traversal, Video ID Sanitization, SSRF & XML Hardening
- **Modified Files:**
  - `web_app.py`
  - `lyrics_provider.py`
  - `downloader.py`
  - `podcast_service.py`
  - `tests/test_wallpaper_folder.py`
  - `tests/test_podcasts.py`
- **Solution Implemented:**
  1. **Approved Wallpaper Directory Registry (`web_app.py`):** Added `_APPROVED_WALLPAPER_DIRS`, `_is_blocked_system_dir`, `_register_wallpaper_dir`, and `_is_safe_wallpaper_path`. `POST /api/wallpaper/scan-local-folder` blocks system/root directories and registers scanned directories; `GET /api/wallpaper/local-file` rejects any path outside approved wallpaper/library folders with HTTP `403`.
  2. **Media Path Guards on Edit & Alignment (`web_app.py`, `lyrics_provider.py`):** Enforced `is_safe_media_path()` in `POST /api/track/edit` and `POST /api/lyrics/align` (HTTP `403` on rejection), checked `update_track_tags()` return status, and restricted `lyrics_provider.fetch_lyrics` local `.lrc` sidecar reads to `DOWNLOADS` / configured `library_folders`.
  3. **`video_id` & Download URL Validation (`downloader.py`):** Added `_sanitize_video_id` (`^[A-Za-z0-9_-]{6,32}$`) across `get_cached_audio_file`, `cache_stream_audio`, `extract_stream_url`, `extract_video_stream_url`, and `prewarm_stream_url`, enforced `STREAM_CACHE_DIR` `is_relative_to()` confinement, and added `_is_safe_download_url` to `start_download` and `extract_playlist_info`. (Also fixed the `cache_stream_audio` lock-wait deadlock and response closing under `P1-02`.)
  4. **SSRF & XML Injection Protection (`web_app.py`, `podcast_service.py`):** Added `_is_safe_external_url` and `_validate_feed_url` blocking localhost, `.local`/`.internal`, and private/loopback/link-local/reserved IPs (including redirect targets), capped response sizes (15 MB wallpapers, 5 MB RSS feeds), blocked `<!DOCTYPE` / `<!ENTITY` XML declarations, filtered non-audio enclosures, and fixed module-level `requests as req` & `logger` imports in `web_app.py`.

---

## `P0-04` Stored & Reflected DOM XSS Hardening
- **Modified Files:**
  - `static/connect.js`
  - `static/dj_ui.js`
  - `static/smart_playlists.js`
  - `static/theme_studio.js`
  - `static/app.js`
  - `static/mobile.js`
  - `static/fullscreen.js`
  - `static/command_palette.js`
- **Solution Implemented:**
  1. Escaped peer-controlled `d.name` and `d.device_id` in `connect.js` (`renderDevicesModal`).
  2. Escaped search `query`, `t.id`, `t.title`, `t.artist`, and `t.artwork_url` in `dj_ui.js` (`_renderModalList`).
  3. Escaped `p.id`, `p.badge`, `p.accent`, `p.gradient`, `p.icon`, `p.sample_thumbnails`, `t.id`, `t.artwork_url`, `item.name`, `item.blobUrl`, `item.color`, and `artworkUrl` across `smart_playlists.js`, `theme_studio.js`, `app.js`, `mobile.js`, `fullscreen.js`, and `command_palette.js`.

---

## `P1-01` & `P1-02` Backend Runtime Crashes, Deadlocks & Thread Safety
- **Modified Files:**
  - `recommendation_engine.py`
  - `db_store.py`
  - `downloader.py`
  - `discord_rpc.py`
  - `lyrics_aligner.py`
  - `web_app.py`
- **Solution Implemented:**
  1. **Fixed `NameError` / `AttributeError` Crashes:** Added `from pathlib import Path` in `recommendation_engine.py` (fixing `compute_weekly_sound_rewind`), added `requests as req` & `logger` in `web_app.py`, and guarded optional `None` strings in `db_store.upsert_track_metadata`.
  2. **Resolved 25s Deadlock & Cancellation Overwrite (`downloader.py`):** Moved `wait_event.wait(timeout=25)` outside `_stream_download_lock` in `cache_stream_audio`, wrapped streaming `requests.get` in `try/finally: resp.close()`, preserved `"cancelled"` status in `_worker` when `cancel_flag` is set, and serialized `_search_ydl.extract_info` with `_search_ydl_lock`.
  3. **Thread-Safe Caches & Locks:** Added `_cache_lock` (`RLock`) around `_genre_cache`, `_artist_sim_cache`, `_title_sim_cache`, and `_clean_cache` in `recommendation_engine.py`; guarded `_bg_fetch_running` with `_bg_fetch_lock`; added `_whisper_model_lock` double-checked locking in `lyrics_aligner.get_whisper_model`; fixed `_normalize_token` so real words ending in `-in` (`skin`, `begin`, etc.) are not corrupted.
  4. **Discord RPC Thread Safety & Handshake Fix (`discord_rpc.py`):** Protected pipe/connection state with `RLock`, made `stop()` non-blocking (`put_nowait`), added Unix socket timeouts, and ensured `_connect()` disconnects and returns `False` on `ERROR` or missing `READY` handshake.
  5. **Shadowed `_scan_state` & Stale Category Fix (`web_app.py`):** Removed the local `_scan_state` dict shadowing `library_service._scan_state` so `/api/rescan/status` reports real progress, and computed `categories` after saving `job["category"]` in `download_status`.

---

## `P1-03` & `P1-04` Service Logic, Persistence & SQLite Transaction Fixes
- **Modified Files:**
  - `db_store.py`
  - `podcast_service.py`
  - `lastfm_service.py`
  - `library_service.py`
  - `metadata_enricher.py`
  - `artist_album_service.py`
  - `lyrics_provider.py`
  - `tests/test_db_store.py`, `tests/test_podcasts.py`, `tests/test_lastfm.py`, `tests/test_artist_album.py`, `tests/test_metadata_enricher.py`, `tests/test_lyrics_engine.py`
- **Solution Implemented:**
  1. **SQLite Transaction & State Integrity (`db_store.py`):** Updated `save_state_dict` to delete playlists absent from the incoming payload, preserve `history` recency order via `reversed(state_dict["history"][:100])`, and avoid nested `with conn:` transactions using `_save_user_settings_in_tx` / `_save_playback_queue_in_tx`; updated `add_track_to_playlist` to avoid nesting `create_playlist`'s transaction block.
  2. **Podcast Re-Subscription & Episode Ordering (`podcast_service.py`):** Replaced `INSERT OR REPLACE INTO podcasts` with `INSERT ... ON CONFLICT(id) DO UPDATE SET ...` in `subscribe_podcast` so `ON DELETE CASCADE` never wipes saved episode `playback_position` / `is_played` rows, and sorted `get_podcast_details` episodes by `rowid ASC` rather than `updated_at DESC`.
  3. **Last.fm Signature on Session Exchange (`lastfm_service.py`):** Updated `_call_api` to include `api_sig` when `method` is `auth.getSession` or `auth.getMobileSession` (in addition to authenticated `session_key` calls) without mutating the caller's `params` dictionary.
  4. **Library Scanning, Tagging & Smart Playlists (`library_service.py`):** Added `mtime` to scanned track dicts (fixing `"recently-added"` smart playlist sorting), preserved external `http(s)://` `artwork_url` values during DB metadata merges, excluded `pod:` URIs from missing-file checks, stripped existing `APIC` frames via `tags.delall("APIC")` in `update_track_tags`, and invalidated `_last_scan_time` after tag edits.
  5. **Metadata Enricher & Exact Artist/Album Filtering (`metadata_enricher.py`, `artist_album_service.py`):** Updated `query_itunes_metadata` to strip only recognized media extensions rather than splitting on `"."` (preserving titles like `"Mr. Brightside"`), treated `"Local collection"` / `"Local files"` as placeholders eligible for enrichment, escaped `"` in MusicBrainz queries, excluded `missing` tracks in `artist_album_service`, and switched artist/album detail lookups to exact normalized equality (`a == target`, `alb == target`).
  6. **Thread-Safe Lyrics Cache & Clear/Refresh Preservation (`lyrics_provider.py`):** Protected `_memory_cache` with `threading.RLock()` via `_mem_get`, `_mem_set`, and `_mem_delete_matching`, prevented empty `artist`/`title` strings in `clear_cached_lyrics` from wiping unrelated cache entries, and preserved `custom` / `auto_aligned` cached lyrics across `fetch_lyrics(..., force_refresh=True)`.

---

## `P1-05` Frontend API Mismatches, Broken Selectors, HTML Structure & Audio/Queue Sync
- **Modified Files:**
  - `templates/components/fullscreen_player.html`
  - `static/dj_ui.js`
  - `static/app.js`
  - `static/smart_playlists.js`
  - `static/podcasts.js`
  - `static/mobile.js`
  - `static/fullscreen.js`
- **Solution Implemented:**
  1. **Balanced Fullscreen Visual Modes DOM (`templates/components/fullscreen_player.html`):** Added the missing closing `</div>` for `#mode-lyrics` and removed the unmatched extra closing `</div>` in `#fs-dock-island` (`159` opening / `159` closing `<div>` tags verified).
  2. **DJ Studio Selector & Visibility (`static/dj_ui.js`):** Replaced `#view-dj-studio` and `style.display` checks with `#dj-studio-view` and `.classList.contains('hidden')` to match `templates/views/dj_studio_view.html`.
  3. **Audio Proxy Listener Tracking & Queue/API Alignment (`static/app.js`, `static/fullscreen.js`, `static/smart_playlists.js`):** Tracked wrapped dual-deck listeners per `(type, listener)` in `_audioWrappedByType` so `audio.removeEventListener()` cleanly detaches Deck A/B handlers; exposed `window.queue` and `window.currentIndex` accessors backed by `app.js` lexical state; exposed `window.toggleFavorite`, `window.addToQueue`, and `window._encodeTrackIdHex`; wired `.fav-btn` and `.queue-add-btn` click handlers in `smart_playlists.js`; fixed `#prev` -> `#previous`, `#favorite-view` -> `#favorites-view`, `#fs-theme-studio` -> `#fs-theme-studio-sheet`, `/api/user-settings` -> `/api/settings`, `/api/track/<id>/artwork` -> `/api/artwork/<hex>`, download polling termination on `'error'`/`'cancelled'`, and Last.fm `onTrackStart`/`onTimeUpdate` hooks.
  4. **Podcast Player Timing & Artwork Rendering (`static/podcasts.js`):** Waited for `loadedmetadata` before seeking saved `playback_position`, rendered an `<img>` element inside `#now-art` instead of assigning `.src` onto a `<div>`, and auto-cleared `_saveInterval` when `audioEl.src` switches away from the podcast episode.
  5. **Mobile Web Fixes (`static/mobile.js`):** Matched backend `'done'` (plus `'cancelled'`) in `pollDownloadJob`, applied `state.localFilter` grouping (`artists`, `albums`, `folders`) in `renderLocalTracks()`, guarded scrubbing/updates when `!Number.isFinite(audio.duration) || audio.duration <= 0`, and bounded consecutive `error` auto-skips to `state.queue.length` to stop infinite skip loops.

---

## `P1-06` Flutter Mobile App Stability, Download Contract & Async I/O (`mobile/`)
- **Modified Files:**
  - `mobile/lib/providers/player_provider.dart`
  - `mobile/lib/services/youtube_service.dart`
  - `mobile/lib/services/audio_handler.dart`
  - `mobile/lib/services/local_audio_service.dart`
- **Solution Implemented:**
  1. **Async Play Request Ordering, Bounded Auto-Skip & Subscription Cleanup (`player_provider.dart`):** Added monotonic `_playRequestId` sequence guard in `playTrack` to discard stale async stream resolutions when users tap another song mid-fetch; added `_scheduleAutoSkip()` that verifies `requestId == _playRequestId`, resets `_isTransitioning` cleanly, and caps consecutive error auto-skips at 5 (resetting on active playback or new queue); tracked and cancelled all 4 audio stream subscriptions inside `dispose()`.
  2. **Safe Duration Parsing & Actual Local Device Download (`youtube_service.dart`):** Cast server search durations via `(item['duration'] as num?)?.toInt() ?? 0` to prevent `double`-to-`int?` cast exceptions; extracted shared `_downloadStreamToFile()` helper (with partial-file cleanup on failure/empty stream) and updated `downloadToLocal()` to download audio bytes from `/api/youtube/stream/<id>` onto device storage instead of returning `true` immediately after server-side job queuing.
  3. **Handler Stream Cancellation (`audio_handler.dart`):** Stored `_playbackEventSub` and `_playerStateSub` and cancelled them in `disposePlayer()`.
  4. **Non-Blocking Directory Scan (`local_audio_service.dart`):** Replaced blocking `dir.listSync(...)` and `entity.lastModifiedSync()` calls with `await dir.list(...).toList()` and `await entity.lastModified()`.

---

## CI / Host Portability Improvement (`tests/test_downloader.py`)
- Updated `test_ffmpeg_detection_and_options` to provision an isolated temporary FFmpeg binary via `FFMPEG_LOCATION` instead of requiring FFmpeg to be pre-installed globally on the host OS, and added `test_sanitize_video_id_rejects_traversal`.
