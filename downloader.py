"""
downloader.py — Linus Download Manager (v2)
Uses yt_dlp to download audio/video from YouTube and other supported sites.

Supported audio formats : mp3, m4a, ogg, flac, wav, opus
Supported audio qualities: 32, 64, 128, 192, 256, 320 kbps
Supported video formats  : mp4, webm, mkv
Supported video qualities: 144p, 240p, 360p, 480p, 720p, 1080p, 1440p, 2160p (4K), best

Downloads run in background threads; progress is tracked per job.
"""

import ipaddress
import json
import re
import socket
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests
import db_store as db

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")


def _sanitize_video_id(video_id: str) -> str | None:
    """Validates a YouTube video_id to prevent path traversal, glob injection, and URL injection."""
    if not video_id:
        return None
    clean_id = str(video_id).replace("yt:", "").strip()
    if not _VIDEO_ID_RE.fullmatch(clean_id):
        return None
    return clean_id


def _is_safe_download_url(url: str) -> bool:
    """Rejects non-http(s) schemes and private/loopback/internal hosts."""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal")):
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_unspecified:
            return False
    except ValueError:
        pass
    return True

# Force IPv4 socket resolution on Windows by default (eliminates 20-40s dual-stack IPv6 timeouts).
# Opt in/out anywhere via LINUS_FORCE_IPV4=1|0 so IPv6-only Linux/Docker hosts keep working.
import os as _os
import sys as _sys
_force_ipv4_env = _os.environ.get("LINUS_FORCE_IPV4", "").strip().lower()
_should_force_ipv4 = (
    _force_ipv4_env in ("1", "true", "yes")
    if _force_ipv4_env
    else _sys.platform == "win32"
)
if _should_force_ipv4:
    try:
        import urllib3.util.connection as urllib3_cn
        def _allowed_gai_family():
            return socket.AF_INET
        urllib3_cn.allowed_gai_family = _allowed_gai_family
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ROOT_DIR = Path(__file__).resolve().parent
DOWNLOADS_DIR = ROOT_DIR / "downloads"
STREAM_CACHE_DIR = ROOT_DIR / "stream_cache"

AUDIO_FORMATS  = {"mp3", "m4a", "ogg", "flac", "wav", "opus"}
AUDIO_QUALITIES = {"32", "64", "128", "192", "256", "320"}

VIDEO_FORMATS   = {"mp4", "webm", "mkv"}
VIDEO_HEIGHTS   = {"144", "240", "360", "480", "720", "1080", "1440", "2160", "best"}


def find_cookie_file() -> Path | None:
    """
    Search for a valid YouTube cookies.txt file in standard locations:
    1. Environment variable YOUTUBE_COOKIE_FILE (absolute or relative to project root)
    2. Project root cookies.txt or youtube_cookies.txt
    3. cookie/cookies.txt, cookies/cookies.txt, or downloads/cookies.txt
    """
    import os
    env_path = os.environ.get("YOUTUBE_COOKIE_FILE", "").strip()
    if env_path:
        p = Path(env_path)
        if not p.is_absolute():
            p = ROOT_DIR / p
        if p.is_file():
            return p
    for candidate in [
        ROOT_DIR / "cookies.txt",
        ROOT_DIR / "youtube_cookies.txt",
        ROOT_DIR / "cookie" / "cookies.txt",
        ROOT_DIR / "cookies" / "cookies.txt",
        DOWNLOADS_DIR / "cookies.txt",
    ]:
        if candidate.is_file():
            return candidate
    return None


def find_ffmpeg_dir() -> Path | None:
    r"""
    Search for FFmpeg binary directory in priority order:
    1. Environment variable FFMPEG_LOCATION or FFMPEG_PATH
    2. Bundled in project: ROOT_DIR / "ffmpeg-9.0.2-full_build" / "bin"
    3. Bundled in project: ROOT_DIR / "ffmpeg" / "bin" or ROOT_DIR / "bin"
    4. System PATH check via shutil.which("ffmpeg")
    """
    import os
    import shutil

    env_loc = os.environ.get("FFMPEG_LOCATION") or os.environ.get("FFMPEG_PATH")
    if env_loc:
        p = Path(env_loc)
        if not p.is_absolute():
            p = ROOT_DIR / p
        if p.is_file() and p.name.lower().startswith("ffmpeg"):
            return p.parent
        if p.is_dir():
            if (p / "ffmpeg.exe").is_file() or (p / "ffmpeg").is_file():
                return p
            if (p / "bin" / "ffmpeg.exe").is_file():
                return p / "bin"

    candidates = [
        ROOT_DIR / "ffmpeg-9.0.2-full_build" / "bin",
        ROOT_DIR / "ffmpeg" / "bin",
        ROOT_DIR / "bin",
        ROOT_DIR / "ffmpeg-9.0.2-full_build",
    ]
    for c in candidates:
        if (c / "ffmpeg.exe").is_file() or (c / "ffmpeg").is_file():
            return c

    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return Path(sys_ffmpeg).parent

    return None


def setup_ffmpeg_env() -> str | None:
    """Ensure FFmpeg bin directory is in os.environ['PATH'] so all subprocesses find it."""
    import os
    f_dir = find_ffmpeg_dir()
    if f_dir and f_dir.is_dir():
        f_dir_str = str(f_dir)
        cur_path = os.environ.get("PATH", "")
        if f_dir_str not in cur_path.split(os.pathsep):
            os.environ["PATH"] = f_dir_str + os.pathsep + cur_path
        os.environ["FFMPEG_LOCATION"] = f_dir_str
        return f_dir_str
    return None


_FFMPEG_DIR = setup_ffmpeg_env()


def get_youtube_base_opts(clients: list[str] | None = None) -> dict:
    """
    Common options for all yt-dlp YouTube interactions:
    - Node.js JS runtime for JS challenge solving
    - EJS component for signature deciphering
    - Automatic cookie file detection (cookies.txt)
    - Full FFmpeg integration for best-quality video+audio merging
    """
    import os
    cookie_path = find_cookie_file()

    opts = {
        "source_address": "0.0.0.0",
        "js_runtimes": {"node": {}},
        "remote_components": ["ejs:github"],
    }

    if clients is not None:
        opts["extractor_args"] = {
            "youtube": {
                "player_client": clients,
            }
        }

    f_dir = _FFMPEG_DIR or setup_ffmpeg_env()
    if f_dir:
        opts["ffmpeg_location"] = f_dir

    if cookie_path:
        opts["cookiefile"] = str(cookie_path)
    elif os.environ.get("YOUTUBE_COOKIES_BROWSER"):
        opts["cookiesfrombrowser"] = (os.environ["YOUTUBE_COOKIES_BROWSER"].strip(),)

    return opts

# ---------------------------------------------------------------------------
# In-memory job store
# ---------------------------------------------------------------------------

_jobs: dict = {}   # job_id -> dict
_lock = threading.Lock()


def _new_job(url: str, opts: dict) -> str:
    job_id = str(uuid.uuid4())[:8]   # short ID for display
    with _lock:
        _jobs[job_id] = {
            "id":         job_id,
            "url":        url,
            "status":     "queued",   # queued | downloading | processing | done | error
            "percent":    0.0,
            "speed":      "",
            "eta":        "",
            "title":      "",
            "filename":   "",
            "error":      "",
            # user-supplied metadata
            "media_type":    opts.get("media_type", "audio"),
            "format":        opts.get("format", "mp3"),
            "quality":       opts.get("quality", "192"),
            "category":      opts.get("category", "").strip(),
            "started_at":    time.time(),
            "finished_at":   None,
        }
    return job_id


def get_job(job_id: str) -> dict | None:
    with _lock:
        return dict(_jobs[job_id]) if job_id in _jobs else None


def list_jobs() -> list:
    with _lock:
        return [dict(j) for j in _jobs.values()]


# ---------------------------------------------------------------------------
# Windows filename safety
# ---------------------------------------------------------------------------

# Characters Windows forbids in filenames (plus full-width Unicode equivalents
# that yt-dlp sometimes copies verbatim from video titles on YouTube).
_WIN_ILLEGAL = str.maketrans({
    # Standard illegal chars
    '<': '(', '>': ')', ':': '-', '"': "'", '/': '-',
    '\\': '-', '|': '-', '?': '', '*': '',
    # Full-width variants used in Japanese / Korean video titles
    '\uff02': "'",   # ＂ FULLWIDTH QUOTATION MARK
    '\uff1c': '(',  # ＜ FULLWIDTH LESS-THAN SIGN
    '\uff1e': ')',  # ＞ FULLWIDTH GREATER-THAN SIGN
    '\uff1a': '-',  # ： FULLWIDTH COLON
    '\uff0f': '-',  # ／ FULLWIDTH SOLIDUS
    '\uff3c': '-',  # ＼ FULLWIDTH REVERSE SOLIDUS
    '\uff5c': '-',  # ｜ FULLWIDTH VERTICAL LINE
    '\uff1f': '',   # ？ FULLWIDTH QUESTION MARK
    '\uff0a': '',   # ＊ FULLWIDTH ASTERISK
})


def _safe_title_hook(job_id: str):
    """
    Post-processing hook: rename the downloaded file if its title contains
    Windows-illegal characters that yt-dlp didn't sanitize.
    This runs after the file is already written so no rename race occurs.
    """
    import os, re

    def hook(d):
        if d["status"] != "finished":
            return
        filepath = d.get("filename", "")
        if not filepath:
            return
        directory = os.path.dirname(filepath)
        basename  = os.path.basename(filepath)
        safe_name = basename.translate(_WIN_ILLEGAL)
        # Collapse multiple spaces / dashes
        safe_name = re.sub(r'[\s\-]{2,}', ' ', safe_name).strip()
        safe_path = os.path.join(directory, safe_name)
        if safe_path != filepath and os.path.exists(filepath):
            try:
                os.rename(filepath, safe_path)
                with _lock:
                    job = _jobs.get(job_id)
                    if job:
                        job["filename"] = safe_path
            except OSError:
                pass   # file was already renamed by yt-dlp itself

    return hook


# ---------------------------------------------------------------------------
# yt-dlp progress hook
# ---------------------------------------------------------------------------

def _make_progress_hook(job_id: str):
    def hook(d):
        with _lock:
            job = _jobs.get(job_id)
            if not job:
                return

            if job.get("cancel_flag"):
                raise Exception("Download cancelled by user.")

            if d["status"] == "downloading":
                raw_pct = d.get("_percent_str", "0%").replace("%", "").strip()
                try:
                    pct = float(raw_pct)
                except ValueError:
                    pct = 0.0
                job["status"]   = "downloading"
                job["percent"]  = pct
                job["speed"]    = d.get("_speed_str", "").strip()
                job["eta"]      = d.get("_eta_str", "").strip()
                job["filename"] = str(d.get("filename", ""))
                info = d.get("info_dict") or {}
                if info.get("title"):
                    job["title"] = info["title"]

            elif d["status"] == "finished":
                job["status"]   = "processing"
                job["percent"]  = 99.0
                job["filename"] = str(d.get("filename", ""))
                info = d.get("info_dict") or {}
                if info.get("title"):
                    job["title"] = info["title"]

    return hook


# ---------------------------------------------------------------------------
# yt-dlp option builders
# ---------------------------------------------------------------------------

def _build_audio_opts(job_id: str, fmt: str, quality: str) -> dict:
    """
    Build yt-dlp options for audio extraction.
    fmt     : one of AUDIO_FORMATS
    quality : kbps string, one of AUDIO_QUALITIES
    """
    DOWNLOADS_DIR.mkdir(exist_ok=True)

    postprocessors = [
        {
            "key":              "FFmpegExtractAudio",
            "preferredcodec":   fmt,
            "preferredquality": quality,
        }
    ]

    # embed thumbnail as cover art for mp3 / m4a
    if fmt in {"mp3", "m4a"}:
        postprocessors.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg"})
        postprocessors.append({"key": "EmbedThumbnail"})
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})

    opts = get_youtube_base_opts()
    opts.update({
        "format":               "bestaudio/best",
        "format_sort":          ["abr", "acodec", "size"],
        "outtmpl":              str(DOWNLOADS_DIR / "%(title)s.%(ext)s"),
        "writethumbnail":       fmt in {"mp3", "m4a"},
        "postprocessors":       postprocessors,
        "progress_hooks":       [_make_progress_hook(job_id)],
        "postprocessor_hooks":  [_safe_title_hook(job_id)],
        "quiet":                True,
        "no_warnings":          True,
        "ignoreerrors":         False,
        "noplaylist":           True,
        # ── Windows filename safety ──────────────────────────────────────────
        "windowsfilenames":     True,
        "retries":              10,
        "file_access_retries":  10,
    })
    return opts


def _build_video_opts(job_id: str, fmt: str, height: str) -> dict:
    """
    Build yt-dlp options for video download.
    fmt    : one of VIDEO_FORMATS
    height : pixel height string, e.g. "720", or "best"
    """
    DOWNLOADS_DIR.mkdir(exist_ok=True)

    if height == "best":
        fmt_selector = "bestvideo*+bestaudio/best"
    else:
        fmt_selector = (
            f"bestvideo*[height<={height}]+bestaudio"
            f"/best[height<={height}]"
            f"/best"
        )

    postprocessors = [
        {"key": "FFmpegThumbnailsConvertor", "format": "jpg"},
        {"key": "FFmpegMetadata", "add_metadata": True},
    ]
    if fmt in {"mp4", "mkv", "webm"}:
        postprocessors.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})

    opts = get_youtube_base_opts()
    opts.update({
        "format":               fmt_selector,
        "format_sort":          ["res", "fps", "tbr", "size", "br"],
        "outtmpl":              str(DOWNLOADS_DIR / "%(title)s.%(ext)s"),
        "merge_output_format":  fmt,
        "writethumbnail":       True,
        "postprocessors":       postprocessors,
        "progress_hooks":       [_make_progress_hook(job_id)],
        "postprocessor_hooks":  [_safe_title_hook(job_id)],
        "quiet":                True,
        "no_warnings":          True,
        "ignoreerrors":         False,
        "noplaylist":           True,
        # ── Windows filename safety ──────────────────────────────────────────
        "windowsfilenames":     True,
        "retries":              10,
        "file_access_retries":  10,
    })
    return opts


# ---------------------------------------------------------------------------
# Worker thread
# ---------------------------------------------------------------------------

def _worker(job_id: str, url: str, ydl_opts: dict):
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            # Grab title from info if hook didn't catch it
            with _lock:
                job = _jobs.get(job_id)
                if job and not job["title"] and info:
                    job["title"] = info.get("title", "")

        with _lock:
            job = _jobs.get(job_id)
            if job:
                if job.get("cancel_flag") or job.get("status") == "cancelled":
                    job["status"] = "cancelled"
                else:
                    job["status"] = "done"
                    job["percent"] = 100.0
                job["finished_at"] = time.time()

    except Exception as exc:
        with _lock:
            job = _jobs.get(job_id)
            if job:
                if job.get("cancel_flag") or job.get("status") == "cancelled":
                    job["status"] = "cancelled"
                else:
                    job["status"] = "error"
                    job["error"] = str(exc)
                job["finished_at"] = time.time()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def cancel_download(job_id: str) -> bool:
    with _lock:
        job = _jobs.get(job_id)
        if job and job["status"] in ("queued", "downloading", "processing"):
            job["cancel_flag"] = True
            job["status"] = "cancelled"
            job["finished_at"] = time.time()
            return True
    return False

def start_download(url: str, opts: dict) -> str:
    """
    Start a download in a background thread.
    Returns job_id immediately.

    opts keys (all optional with defaults):
        media_type : "audio" | "video"  (default "audio")
        format     : audio format or video container
        quality    : kbps for audio | pixel height for video (or "best")
        category   : free-text tag
    """
    if not _is_safe_download_url(url):
        raise ValueError("Invalid or unsafe download URL.")

    job_id     = _new_job(url, opts)
    media_type = opts.get("media_type", "audio")
    fmt        = opts.get("format", "mp3").lower()
    quality    = str(opts.get("quality", "192"))

    if media_type == "video":
        fmt      = fmt if fmt in VIDEO_FORMATS else "mp4"
        height   = quality if quality in VIDEO_HEIGHTS else "best"
        ydl_opts = _build_video_opts(job_id, fmt, height)
    else:
        fmt      = fmt if fmt in AUDIO_FORMATS else "mp3"
        quality  = quality if quality in AUDIO_QUALITIES else "192"
        ydl_opts = _build_audio_opts(job_id, fmt, quality)

    thread = threading.Thread(
        target=_worker, args=(job_id, url, ydl_opts), daemon=True
    )
    thread.start()
    return job_id


def validate_options(media_type: str, fmt: str, quality: str) -> str | None:
    """
    Returns an error message string if invalid, else None.
    """
    if media_type not in {"audio", "video"}:
        return "media_type must be 'audio' or 'video'."
    if media_type == "audio":
        if fmt not in AUDIO_FORMATS:
            return f"Unsupported audio format '{fmt}'. Choose: {', '.join(sorted(AUDIO_FORMATS))}."
        if quality not in AUDIO_QUALITIES:
            return f"Unsupported quality '{quality}'. Choose: {', '.join(sorted(AUDIO_QUALITIES, key=int))} kbps."
    else:
        if fmt not in VIDEO_FORMATS:
            return f"Unsupported video format '{fmt}'. Choose: {', '.join(sorted(VIDEO_FORMATS))}."
        if quality not in VIDEO_HEIGHTS:
            return f"Unsupported video quality '{quality}'. Choose: {', '.join(sorted(VIDEO_HEIGHTS, key=lambda x: 0 if x=='best' else int(x)))}."
    return None


# ---------------------------------------------------------------------------
# YouTube Search with pagination cache
# ---------------------------------------------------------------------------

_search_cache: dict = {}   # query_lower -> {"results": [...], "_time": float}
_search_cache_lock = threading.Lock()
_SEARCH_CACHE_TTL = 300    # 5 minutes in memory

_search_ydl = None
_search_ydl_lock = threading.Lock()


def _get_search_ydl():
    global _search_ydl
    with _search_ydl_lock:
        if _search_ydl is None:
            import yt_dlp
            ydl_opts = get_youtube_base_opts()
            ydl_opts.update({
                "extract_flat": True,
                "skip_download": True,
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": 5,
                "source_address": "0.0.0.0",
            })
            # Remove remote components and JS runtimes for flat search to eliminate network stalls
            ydl_opts.pop("remote_components", None)
            ydl_opts.pop("js_runtimes", None)
            _search_ydl = yt_dlp.YoutubeDL(ydl_opts)
        return _search_ydl


def _search_youtube_innertube(query: str, limit: int = 20) -> list[dict]:
    """Ultra-fast direct YouTube Innertube search returning results in ~1s."""
    try:
        url = "https://www.youtube.com/youtubei/v1/search"
        payload = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": "2.20240228.01.00",
                    "hl": "en",
                    "gl": "US"
                }
            },
            "query": query
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Content-Type": "application/json"
        }
        resp = requests.post(url, json=payload, headers=headers, timeout=4)
        if resp.status_code != 200:
            return []
        data = resp.json()
        results = []
        contents = (
            data.get("contents", {})
            .get("twoColumnSearchResultsRenderer", {})
            .get("primaryContents", {})
            .get("sectionListRenderer", {})
            .get("contents", [])
        )
        for section in contents:
            items = section.get("itemSectionRenderer", {}).get("contents", [])
            for item in items:
                v = item.get("videoRenderer")
                if not v:
                    continue
                vid_id = v.get("videoId")
                if not vid_id:
                    continue
                title = "".join(r.get("text", "") for r in v.get("title", {}).get("runs", []))
                artist = "".join(r.get("text", "") for r in v.get("ownerText", {}).get("runs", []))
                dur_str = v.get("lengthText", {}).get("simpleText", "")
                thumbs = v.get("thumbnail", {}).get("thumbnails", [])
                thumb = thumbs[-1].get("url") if thumbs else f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"
                sec = 0
                if dur_str:
                    parts = dur_str.split(":")
                    if len(parts) == 2:
                        sec = int(parts[0]) * 60 + int(parts[1])
                    elif len(parts) == 3:
                        sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
                results.append({
                    "id": vid_id,
                    "url": f"https://www.youtube.com/watch?v={vid_id}",
                    "title": title or "Unknown Track",
                    "artist": artist or "YouTube",
                    "duration": sec,
                    "duration_string": dur_str,
                    "thumbnail": thumb,
                    "view_count": 0,
                })
                if len(results) >= limit:
                    break
            if len(results) >= limit:
                break
        return results
    except Exception:
        return []


def search_youtube(query: str, limit: int = 12, offset: int = 0) -> list[dict]:
    """
    Perform an ultra-fast non-downloading search on YouTube with multi-tier caching:
    - Tier 1: In-memory RAM cache (<1ms)
    - Tier 2: Persistent SQLite search_cache (<5ms)
    - Tier 2.5: Direct Innertube Web Search API (~1s)
    - Tier 3: Warm persistent yt-dlp session with IPv4 forced (~3s)
    Supports offset-based pagination with result caching.
    """
    if not query or not query.strip():
        return []

    cache_key = query.strip().lower()
    total_needed = offset + limit

    # 1. Try Tier 1: In-memory RAM cache
    with _search_cache_lock:
        cached = _search_cache.get(cache_key)
        if cached and time.time() - cached["_time"] < _SEARCH_CACHE_TTL:
            if total_needed <= len(cached["results"]):
                return cached["results"][offset:total_needed]

    # 2. Try Tier 2: Persistent SQLite cache
    db_cached = db.get_search_cache(cache_key, max_age_seconds=86400.0)
    if db_cached and len(db_cached) >= total_needed:
        with _search_cache_lock:
            _search_cache[cache_key] = {"results": db_cached, "_time": time.time()}
        return db_cached[offset:total_needed]

    # 2.5 Try Tier 2.5: Fast Innertube Search (~1s)
    innertube_results = _search_youtube_innertube(query, limit=max(total_needed, 20))
    if innertube_results and len(innertube_results) >= total_needed:
        with _search_cache_lock:
            _search_cache[cache_key] = {"results": innertube_results, "_time": time.time()}
        db.set_search_cache(cache_key, innertube_results)
        return innertube_results[offset:total_needed]

    # 3. Tier 3: Fetch from YouTube via warm yt-dlp session (serialized via _search_ydl_lock)
    try:
        fetch_count = max(total_needed, 20)  # Prefetch slightly more to power pagination
        with _search_ydl_lock:
            ydl = _get_search_ydl()
            info = ydl.extract_info(f"ytsearch{fetch_count}:{query.strip()}", download=False)
        entries = info.get("entries") or []
        results = []
        for e in entries:
            if not e:
                continue
            vid_id = e.get("id") or ""
            url = e.get("url") or (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else "")
            thumbnails = e.get("thumbnails") or []
            thumb_url = e.get("thumbnail") or (thumbnails[-1].get("url") if thumbnails else "")

            dur_sec = e.get("duration") or 0
            dur_str = e.get("duration_string") or (
                f"{int(dur_sec // 60)}:{int(dur_sec % 60):02d}" if dur_sec else ""
            )

            results.append({
                "id": vid_id,
                "url": url,
                "title": e.get("title") or "Unknown Track",
                "artist": e.get("uploader") or e.get("channel") or "YouTube",
                "duration": dur_sec,
                "duration_string": dur_str,
                "thumbnail": thumb_url,
                "view_count": e.get("view_count") or 0,
            })

        # Save to both Tier 1 and Tier 2 caches
        if results:
            with _search_cache_lock:
                _search_cache[cache_key] = {"results": results, "_time": time.time()}
            db.set_search_cache(cache_key, results)

        return results[offset:total_needed]
    except Exception as err:
        print(f"[Downloader] YouTube search error: {err}")
        return []


# ---------------------------------------------------------------------------
# YouTube Audio Stream URL Extraction (for in-browser playback)
# ---------------------------------------------------------------------------

_stream_cache: dict = {}   # video_id -> {url, title, ..., _cached_at}
_stream_cache_lock = threading.Lock()
_STREAM_CACHE_TTL = 300    # 5 minutes (YouTube CDN URLs live ~6 hours)


def get_cached_audio_file(video_id: str) -> tuple[Path, str] | None:
    """
    Checks if an audio stream for video_id is already cached on disk and valid (>50KB).
    Returns (Path, mime_type) if found, otherwise None.
    """
    clean_id = _sanitize_video_id(video_id)
    if not clean_id:
        return None
    if not STREAM_CACHE_DIR.exists():
        return None

    cache_root = STREAM_CACHE_DIR.resolve()
    for p in STREAM_CACHE_DIR.glob(f"{clean_id}.*"):
        if p.name.endswith(".part") or p.name.endswith(".json"):
            continue
        try:
            if not p.resolve().is_relative_to(cache_root):
                continue
        except Exception:
            continue
        if p.is_file() and p.stat().st_size > 50000:
            meta_path = STREAM_CACHE_DIR / f"{clean_id}.json"
            mime_type = "audio/mp4"
            if meta_path.exists():
                try:
                    with open(meta_path, "r", encoding="utf-8") as mf:
                        data = json.load(mf)
                        mime_type = data.get("mime_type", mime_type)
                except Exception:
                    pass
            else:
                ext = p.suffix.lstrip(".").lower()
                mime_map = {
                    "m4a": "audio/mp4",
                    "mp4": "audio/mp4",
                    "webm": "audio/webm",
                    "ogg": "audio/ogg",
                    "opus": "audio/ogg",
                }
                mime_type = mime_map.get(ext, "audio/mp4")
            return p, mime_type
    return None


def _cleanup_stream_cache(max_size_mb: int = 500):
    """Prunes stream_cache directory if total size exceeds max_size_mb (LRU based on mtime)."""
    try:
        if not STREAM_CACHE_DIR.exists():
            return
        files = [p for p in STREAM_CACHE_DIR.iterdir() if p.is_file() and not p.name.endswith(".part")]
        total_bytes = sum(p.stat().st_size for p in files)
        max_bytes = max_size_mb * 1024 * 1024
        if total_bytes > max_bytes:
            files.sort(key=lambda p: p.stat().st_mtime)
            for f in files:
                if total_bytes <= max_bytes * 0.8:
                    break
                try:
                    sz = f.stat().st_size
                    base = f.stem
                    companion = STREAM_CACHE_DIR / f"{base}.json"
                    if companion.exists() and f != companion:
                        companion.unlink(missing_ok=True)
                    f.unlink(missing_ok=True)
                    total_bytes -= sz
                except Exception:
                    pass
    except Exception:
        pass


def get_stream_cache_info(max_size_mb: int = 500) -> dict:
    """Returns statistics about the stream cache directory."""
    if not STREAM_CACHE_DIR.exists():
        return {"count": 0, "size_bytes": 0, "size_mb": 0.0, "max_size_mb": max_size_mb}
    try:
        files = [p for p in STREAM_CACHE_DIR.iterdir() if p.is_file() and not p.name.endswith(".json") and not p.name.endswith(".part")]
        total_bytes = sum(p.stat().st_size for p in STREAM_CACHE_DIR.iterdir() if p.is_file())
        return {
            "count": len(files),
            "size_bytes": total_bytes,
            "size_mb": round(total_bytes / (1024 * 1024), 2),
            "max_size_mb": max_size_mb
        }
    except Exception as exc:
        return {"count": 0, "size_bytes": 0, "size_mb": 0.0, "max_size_mb": max_size_mb, "error": str(exc)}


def clear_stream_cache() -> dict:
    """Safely deletes all cached stream files and releases memory cache."""
    cleared_count = 0
    freed_bytes = 0
    with _stream_cache_lock:
        _stream_cache.clear()
    if STREAM_CACHE_DIR.exists():
        for p in list(STREAM_CACHE_DIR.iterdir()):
            if p.is_file():
                try:
                    freed_bytes += p.stat().st_size
                    p.unlink(missing_ok=True)
                    if not p.name.endswith(".json"):
                        cleared_count += 1
                except Exception:
                    pass
    return {
        "status": "success",
        "cleared_count": cleared_count,
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2)
    }



_stream_download_lock = threading.Lock()
_active_stream_downloads: dict[str, threading.Event] = {}
_stream_cache_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="StreamCache")


def cache_stream_audio(video_id: str, background: bool = True) -> Path | None:
    """
    Downloads and caches the YouTube audio stream locally at full network speed.
    Prevents Googlevideo connection resets (WinError 10054) and enables instant seeking / replay.
    If background=True, runs asynchronously in a daemon thread pool (max 2 concurrent).
    Returns Path to cached file if already cached or downloaded, else None.
    """
    clean_id = _sanitize_video_id(video_id)
    if not clean_id:
        return None

    cached = get_cached_audio_file(clean_id)
    if cached:
        return cached[0]

    wait_event: threading.Event | None = None
    with _stream_download_lock:
        if clean_id in _active_stream_downloads:
            if background:
                return None
            wait_event = _active_stream_downloads[clean_id]
        else:
            done_event = threading.Event()
            _active_stream_downloads[clean_id] = done_event

    # Wait outside _stream_download_lock so _worker can acquire the lock and signal done_event
    if wait_event is not None:
        wait_event.wait(timeout=25)
        c = get_cached_audio_file(clean_id)
        return c[0] if c else None

    def _worker():
        part_file = None
        try:
            STREAM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            stream_info = extract_stream_url(clean_id)
            if not stream_info or not stream_info.get("url"):
                return

            raw_ext = re.sub(r"[^a-zA-Z0-9]", "", str(stream_info.get("ext", "m4a"))) or "m4a"
            ext = raw_ext.lower()
            cache_root = STREAM_CACHE_DIR.resolve()
            target_file = (STREAM_CACHE_DIR / f"{clean_id}.{ext}").resolve()
            part_file = (STREAM_CACHE_DIR / f"{clean_id}.{ext}.part").resolve()
            meta_file = (STREAM_CACHE_DIR / f"{clean_id}.json").resolve()
            if not target_file.is_relative_to(cache_root):
                return

            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            }
            if stream_info.get("http_headers"):
                headers.update(stream_info["http_headers"])

            import requests as req
            resp = req.get(stream_info["url"], headers=headers, stream=True, timeout=15)
            try:
                if resp.status_code not in (200, 206):
                    return

                with open(part_file, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
            finally:
                resp.close()

            if part_file.exists() and part_file.stat().st_size > 50000:
                meta = {
                    "mime_type": stream_info.get("mime_type", "audio/mp4"),
                    "ext": ext,
                    "title": stream_info.get("title", ""),
                    "artist": stream_info.get("artist", ""),
                    "duration": stream_info.get("duration", 0),
                    "cached_at": time.time(),
                }
                with open(meta_file, "w", encoding="utf-8") as mf:
                    json.dump(meta, mf)
                part_file.replace(target_file)
                _cleanup_stream_cache()
        except Exception:
            try:
                if part_file and part_file.exists():
                    part_file.unlink(missing_ok=True)
            except Exception:
                pass
        finally:
            with _stream_download_lock:
                _active_stream_downloads.pop(clean_id, None)
            done_event.set()

    if background:
        _stream_cache_executor.submit(_worker)
        return None
    else:
        _worker()
        c = get_cached_audio_file(clean_id)
        return c[0] if c else None


def prewarm_stream_url(video_id: str):
    """
    Asynchronously extracts and caches the direct audio stream in the background.
    Called lookahead while the previous song is still playing so track-to-track transition is 0ms.
    """
    clean_vid = _sanitize_video_id(video_id)
    if not clean_vid:
        return
    cache_stream_audio(clean_vid, background=True)


def _build_configured_cookie_strategy(fmt: str) -> dict | None:
    """
    Build a yt-dlp browser-cookie strategy ONLY when explicitly configured via
    YOUTUBE_COOKIES_BROWSER or when Firefox's profile folder actually exists.
    Prevents overwriting real YouTube errors with missing-browser database errors.
    """
    import os
    env_browser = (os.environ.get("YOUTUBE_COOKIES_BROWSER") or "").strip()
    if env_browser:
        return {
            "cookiesfrombrowser": (env_browser,),
            "js_runtimes": {"node": {}},
            "remote_components": ["ejs:github"],
            "format": fmt,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        }

    # Only auto-probe Firefox when its profile directory is actually present
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    ff_dirs = [
        Path.home() / ".mozilla" / "firefox",
        Path(appdata) / "Mozilla" / "Firefox" / "Profiles" if appdata else None,
        Path(localappdata) / "Packages" if localappdata else None,
    ]
    has_firefox = False
    for d in ff_dirs:
        if not d or not d.exists():
            continue
        if d.name == "Packages":
            if any(p.is_dir() and "Mozilla.Firefox" in p.name for p in d.iterdir()):
                has_firefox = True
                break
        elif any(d.iterdir()):
            has_firefox = True
            break

    if not has_firefox:
        return None

    return {
        "cookiesfrombrowser": ("firefox",),
        "js_runtimes": {"node": {}},
        "remote_components": ["ejs:github"],
        "format": fmt,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }


def _format_ytdlp_error_hint(clean_id: str, err: Exception | None) -> str:
    msg = str(err or "Unknown extraction error")
    lower = msg.lower()
    if "sign in to confirm" in lower or "not a bot" in lower or "429" in lower or "too many requests" in lower:
        return (
            f"{msg} | Hint: YouTube is rate-limiting or requesting sign-in from this IP. "
            f"Export a Netscape-format cookies.txt into '{ROOT_DIR / 'cookies.txt'}' "
            f"(or set YOUTUBE_COOKIE_FILE / YOUTUBE_COOKIES_BROWSER in .env) and restart Linus."
        )
    return msg


def extract_stream_url(video_id: str, force_refresh: bool = False) -> dict | None:
    """
    Extract the best-quality direct audio stream URL for a YouTube video.
    Results are cached for 5 minutes to avoid repeated extraction.
    Uses resilient yt-dlp client/format fallbacks and configured cookies when present.
    Returns dict with url, http_headers, mime_type, title, artist, thumbnail, duration.
    """
    clean_id = _sanitize_video_id(video_id)
    if not clean_id:
        return None

    # 1. Check cache
    if not force_refresh:
        with _stream_cache_lock:
            cached = _stream_cache.get(clean_id)
            if cached and time.time() - cached.get("_cached_at", 0) < _STREAM_CACHE_TTL:
                return cached

    url = f"https://www.youtube.com/watch?v={clean_id}"
    audio_fmt = "bestaudio[ext=m4a]/bestaudio/best[acodec!=none]/best"

    strategies = [
        # Strategy 1: Primary base options (cookies.txt / env browser if configured)
        lambda: {
            **get_youtube_base_opts(),
            "format": audio_fmt,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        },
        # Strategy 2: Alternate mobile client format fallback (supports audio-only & muxed)
        lambda: {
            **get_youtube_base_opts(clients=["android", "ios"]),
            "format": audio_fmt,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        },
    ]

    cookie_strat = _build_configured_cookie_strategy(audio_fmt)
    if cookie_strat is not None:
        strategies.append(lambda: cookie_strat)

    import yt_dlp
    last_err = None

    for strat in strategies:
        try:
            ydl_opts = strat()
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if not info:
                    continue

                stream_url = info.get("url")
                http_headers = info.get("http_headers") or {}
                if not stream_url:
                    formats = info.get("formats") or []
                    playable = [f for f in formats if f.get("url") and f.get("acodec") != "none"]
                    if playable:
                        stream_url = playable[-1]["url"]
                        http_headers = playable[-1].get("http_headers") or http_headers

                if not stream_url:
                    continue

                ext = info.get("ext", "mp4")
                mime_map = {
                    "m4a": "audio/mp4",
                    "mp4": "audio/mp4",
                    "webm": "audio/webm",
                    "ogg": "audio/ogg",
                    "opus": "audio/ogg",
                }
                mime_type = mime_map.get(ext, "audio/mp4")

                result = {
                    "url": stream_url,
                    "http_headers": http_headers,
                    "mime_type": mime_type,
                    "ext": ext,
                    "title": info.get("title", "Unknown"),
                    "artist": info.get("uploader") or info.get("channel") or "YouTube",
                    "thumbnail": info.get("thumbnail", ""),
                    "duration": info.get("duration") or 0,
                    "_cached_at": time.time(),
                }

                with _stream_cache_lock:
                    _stream_cache[clean_id] = result

                return result
        except Exception as exc:
            err_msg = str(exc).lower()
            # Keep the real YouTube error instead of overwriting it with a missing browser DB error
            if "could not find" in err_msg and "cookies database" in err_msg and last_err is not None:
                continue
            last_err = exc
            continue

    print(f"[Downloader] Failed to extract audio stream for {clean_id}: {_format_ytdlp_error_hint(clean_id, last_err)}")
    return None


def extract_video_stream_url(video_id: str, force_refresh: bool = False) -> dict | None:
    """
    Extract the best combined video+audio stream URL for browser playback.
    Prefers mp4 container for widest browser compatibility.
    Cached for 5 minutes.
    """
    clean_id = _sanitize_video_id(video_id)
    if not clean_id:
        return None
    cache_key = f"video:{clean_id}"

    if not force_refresh:
        with _stream_cache_lock:
            cached = _stream_cache.get(cache_key)
            if cached and time.time() - cached.get("_cached_at", 0) < _STREAM_CACHE_TTL:
                return cached

    url = f"https://www.youtube.com/watch?v={clean_id}"

    video_fmt = "best[ext=mp4]/best"
    strategies = [
        lambda: {
            **get_youtube_base_opts(clients=["android"]),
            "format": "best[ext=mp4][height<=1080]/best[ext=mp4]/best[height<=1080]/best",
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        },
        lambda: {
            **get_youtube_base_opts(clients=["android", "ios"]),
            "format": video_fmt,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        },
    ]

    cookie_strat = _build_configured_cookie_strategy(video_fmt)
    if cookie_strat is not None:
        strategies.append(lambda: cookie_strat)

    import yt_dlp
    last_err = None

    for strat in strategies:
        try:
            ydl_opts = strat()
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if not info:
                    continue

                stream_url = info.get("url")
                if not stream_url:
                    formats = info.get("formats") or []
                    playable = [f for f in formats if f.get("url") and f.get("vcodec") != "none"]
                    if playable:
                        stream_url = playable[-1]["url"]

                if not stream_url:
                    continue

                ext = info.get("ext", "mp4")
                height = info.get("height") or 0
                mime_map = {
                    "mp4": "video/mp4",
                    "webm": "video/webm",
                    "mkv": "video/x-matroska",
                }
                mime_type = mime_map.get(ext, "video/mp4")

                result = {
                    "url": stream_url,
                    "mime_type": mime_type,
                    "ext": ext,
                    "height": height,
                    "title": info.get("title", "Unknown"),
                    "artist": info.get("uploader") or info.get("channel") or "YouTube",
                    "thumbnail": info.get("thumbnail", ""),
                    "duration": info.get("duration") or 0,
                    "_cached_at": time.time(),
                }

                with _stream_cache_lock:
                    _stream_cache[cache_key] = result

                return result
        except Exception as exc:
            err_msg = str(exc).lower()
            if "could not find" in err_msg and "cookies database" in err_msg and last_err is not None:
                continue
            last_err = exc
            continue

    print(f"[Downloader] Failed to extract video stream for {clean_id}: {_format_ytdlp_error_hint(clean_id, last_err)}")
    return None


def extract_playlist_info(url: str, limit: int = 150) -> dict | None:
    """
    Extracts metadata for all tracks in a YouTube playlist without downloading audio.
    Supports YouTube, YouTube Music, and watch URLs with list parameters.
    """
    import yt_dlp
    from recommendation_engine import parse_artist_and_title

    clean_url = (url or "").strip()
    if not clean_url or not _is_safe_download_url(clean_url):
        return None

    opts = get_youtube_base_opts()
    opts.update({
        "extract_flat": True,
        "skip_download": True,
        "quiet": True,
        "playlist_items": f"1-{limit}",
        "socket_timeout": 15,
    })

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)
            if not info:
                return None
            entries = info.get("entries") or []
            playlist_title = info.get("title") or "Imported YouTube Playlist"
            uploader = info.get("uploader") or info.get("channel") or "YouTube"

            tracks = []
            seen_ids = set()
            for e in entries:
                if not e:
                    continue
                vid = e.get("id")
                if not vid or vid in seen_ids:
                    continue
                seen_ids.add(vid)

                raw_title = e.get("title") or "Unknown Track"
                raw_uploader = e.get("uploader") or e.get("channel") or uploader
                clean_title, clean_artist, genre = parse_artist_and_title(raw_title, raw_uploader)

                thumb = e.get("thumbnail")
                if not thumb:
                    thumbs = e.get("thumbnails") or []
                    if thumbs:
                        thumb = thumbs[-1].get("url")
                if not thumb:
                    thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

                duration = float(e.get("duration") or 0.0)

                tracks.append({
                    "id": f"yt:{vid}",
                    "video_id": vid,
                    "title": clean_title or raw_title,
                    "artist": clean_artist or raw_uploader or "YouTube",
                    "album": playlist_title,
                    "duration": duration,
                    "artwork_url": thumb,
                    "has_artwork": True,
                    "is_online": True,
                    "genre": genre or "YouTube",
                    "url": f"/api/youtube/stream/{vid}"
                })

            return {
                "title": playlist_title,
                "uploader": uploader,
                "count": len(tracks),
                "thumbnail": tracks[0]["artwork_url"] if tracks else "",
                "tracks": tracks
            }
    except Exception as exc:
        print(f"[Downloader] Playlist extraction error for {clean_url}: {exc}")
        return None


# ---------------------------------------------------------------------------
# Throttled & Cached YouTube RD Radio Fetcher (Prevents HTTP 429 Storms)
# ---------------------------------------------------------------------------

_rd_cache: dict[str, dict] = {}
_rd_inflight: set[str] = set()
_rd_lock = threading.Lock()
_rd_last_request_ts = 0.0
_rd_cooldown_until = 0.0
_RD_CACHE_TTL = 1800.0       # 30 minutes per seed video
_RD_EMPTY_CACHE_TTL = 300.0  # 5 minutes negative cache on empty result
_RD_MIN_INTERVAL = 2.5       # Minimum spacing between outbound RD fetches (seconds)
_RD_COOLDOWN_SECONDS = 600.0 # 10-minute circuit-breaker pause after 429 / bot warning


def is_youtube_rate_limited() -> bool:
    """Returns True when YouTube recently returned HTTP 429 / bot-check backoff."""
    with _rd_lock:
        return time.time() < _rd_cooldown_until


def _trigger_youtube_cooldown(reason: str) -> None:
    global _rd_cooldown_until
    with _rd_lock:
        now = time.time()
        already_cooling = now < _rd_cooldown_until
        _rd_cooldown_until = max(_rd_cooldown_until, now + _RD_COOLDOWN_SECONDS)
    if not already_cooling:
        mins = int(round(_RD_COOLDOWN_SECONDS / 60))
        print(f"[Downloader] YouTube rate-limit backoff active for {mins}m ({reason}). Skipping background RD radio fetches.")


def fetch_youtube_rd_entries(
    video_id: str,
    limit: int = 25,
    max_age_seconds: float = _RD_CACHE_TTL,
    timeout: int = 5,
) -> list[dict]:
    """
    Fetch YouTube Mix (`list=RD<video_id>`) flat entries gently:
      - Tier 1: In-memory TTL cache (shared across all recommendation callers)
      - Tier 2: Persistent SQLite search_cache (`__rd__:<video_id>`)
      - Single-flight dedup (skips duplicate concurrent fetches for the same video_id)
      - Minimum 2.5s spacing between outbound RD fetches (non-blocking skip if too soon)
      - 10-minute circuit-breaker pause on HTTP 429 / bot warnings (including non-fatal yt-dlp warnings)
    Returns a list of lightweight entry dicts, or [] when throttled/cached-empty/unavailable.
    """
    clean_vid = _sanitize_video_id(str(video_id or "").replace("yt:", "").strip())
    if not clean_vid:
        return []

    fetch_limit = max(1, min(int(limit or 25), 50))
    now = time.time()
    db_key = f"__rd__:{clean_vid}"

    # 1. Check RAM cache
    with _rd_lock:
        cached = _rd_cache.get(clean_vid)
        if cached:
            ttl = max_age_seconds if cached["entries"] else _RD_EMPTY_CACHE_TTL
            if (now - cached["_time"]) < ttl:
                return list(cached["entries"][:fetch_limit])

    # 2. Check persistent SQLite cache
    try:
        db_entries = db.get_search_cache(db_key, max_age_seconds=max_age_seconds)
        if isinstance(db_entries, list) and db_entries:
            with _rd_lock:
                _rd_cache[clean_vid] = {"entries": db_entries, "_time": now}
            return list(db_entries[:fetch_limit])
    except Exception:
        pass

    # 3. Check cooldown, spacing gate, and in-flight dedup (non-blocking)
    global _rd_last_request_ts
    with _rd_lock:
        now = time.time()
        if now < _rd_cooldown_until:
            return []
        if clean_vid in _rd_inflight:
            return []
        if (now - _rd_last_request_ts) < _RD_MIN_INTERVAL:
            return []
        _rd_inflight.add(clean_vid)
        _rd_last_request_ts = now

    rate_limited_flag = {"hit": False, "msg": ""}

    class _RateLimitLogger:
        def debug(self, msg):
            pass

        def info(self, msg):
            pass

        def warning(self, msg):
            low = str(msg).lower()
            if "429" in low or "too many requests" in low or "sign in to confirm" in low or "not a bot" in low:
                rate_limited_flag["hit"] = True
                rate_limited_flag["msg"] = str(msg).strip()

        def error(self, msg):
            low = str(msg).lower()
            if "429" in low or "too many requests" in low or "sign in to confirm" in low or "not a bot" in low:
                rate_limited_flag["hit"] = True
                rate_limited_flag["msg"] = str(msg).strip()

    entries: list[dict] = []
    try:
        import yt_dlp
        rd_url = f"https://www.youtube.com/watch?v={clean_vid}&list=RD{clean_vid}"
        ydl_opts = get_youtube_base_opts()
        ydl_opts.update({
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "playlist_items": f"1-{fetch_limit}",
            "socket_timeout": timeout,
            "logger": _RateLimitLogger(),
        })
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(rd_url, download=False) or {}
            raw_entries = info.get("entries") or []
            for e in raw_entries:
                if not isinstance(e, dict) or not e.get("id"):
                    continue
                entries.append({
                    "id": e.get("id"),
                    "title": e.get("title") or "",
                    "uploader": e.get("uploader") or "",
                    "channel": e.get("channel") or "",
                    "duration": e.get("duration") or 0,
                })
    except Exception as exc:
        low = str(exc).lower()
        if "429" in low or "too many requests" in low or "sign in to confirm" in low or "not a bot" in low:
            rate_limited_flag["hit"] = True
            rate_limited_flag["msg"] = str(exc).strip()
    finally:
        with _rd_lock:
            _rd_inflight.discard(clean_vid)

    if rate_limited_flag["hit"]:
        _trigger_youtube_cooldown("HTTP 429 / verification requested")
        return []

    with _rd_lock:
        _rd_cache[clean_vid] = {"entries": entries, "_time": time.time()}

    if entries:
        try:
            db.set_search_cache(db_key, entries)
        except Exception:
            pass

    return list(entries[:fetch_limit])



