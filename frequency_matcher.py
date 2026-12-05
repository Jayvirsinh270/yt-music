"""
frequency_matcher.py — Modular Sonic Frequency & Vibe-Matching Discovery Engine

Computes a target sonic signature (2D Valence/Energy coordinates, BPM band, and
genre affinity) from the user's selected seed singers and discovers matching tracks
across both local and online YouTube Radio (`list=RD...`) sources.

Design principles:
  - Fault-isolated: Every network/YouTube/DB step is independently guarded so a
    single failing artist query or offline environment degrades gracefully.
  - Diversity-enforced: Caps tracks per picked artist so the resulting shelf
    blends ~35% seed favorites with ~65% frequency-matched new artists.
  - Zero circular imports: Pure helpers + lazy imports of `recommendation_engine`
    scoring functions when needed.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import math
from typing import Any

import db_store as db
import downloader as dl
import taste_seeds_service as taste_seeds
import artist_profiler as ap
import vibe_clusterer as vc
import vibe_ranker as vr


def _get_rec_helpers():
    """Lazy import of scoring/building helpers to avoid circular imports."""
    import recommendation_engine as rec
    return rec


def _safe_vibe_coords(title: str, artist: str, genre: str = "") -> tuple[float, float]:
    try:
        rec = _get_rec_helpers()
        return rec.compute_track_vibe_coords(title, artist, genre)
    except Exception:
        return (0.0, 0.0)


def _safe_bpm(title: str, artist: str, genre: str = "") -> float:
    try:
        rec = _get_rec_helpers()
        return float(rec.estimate_track_bpm(title, artist, genre))
    except Exception:
        return 100.0


def _safe_infer_genre(text: str, artist: str = "") -> str:
    try:
        rec = _get_rec_helpers()
        return rec.infer_genre(text, artist=artist) or "Pop"
    except Exception:
        return "Pop"


def compute_seed_frequency_profile(
    seed_artists: list[str],
    seed_tracks: list[dict[str, Any]] | None = None,
    profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Builds a target Sonic Frequency Vector from selected seed singers (using
    `artist_profiler` so any artist worldwide works) and optional seed tracks.
    """
    artists = taste_seeds.normalize_artist_list(seed_artists)
    if not artists:
        return {
            "seed_artists": [],
            "target_vibe_x": 0.0,
            "target_vibe_y": 0.0,
            "target_bpm": 100.0,
            "target_genres": ["Pop"],
            "language": "Global / English",
        }

    prof_map = profiles if profiles is not None else ap.profile_artists_batch(artists)
    vx_samples: list[float] = []
    vy_samples: list[float] = []
    bpm_samples: list[float] = []
    genre_counts: dict[str, float] = {}
    lang_counts: dict[str, float] = {}

    for idx, artist in enumerate(artists):
        weight = max(0.6, 1.0 - idx * 0.08)
        prof = prof_map.get(artist) or {}
        vibe = prof.get("vibe") or [0.0, 0.0]
        vx_samples.append(float(vibe[0]) * weight)
        vy_samples.append(float(vibe[1]) * weight)
        bpm_samples.append(float(prof.get("bpm") or 100.0))
        for g in prof.get("genres") or []:
            genre_counts[g] = genre_counts.get(g, 0.0) + weight
        lang = prof.get("language") or "Global / English"
        lang_counts[lang] = lang_counts.get(lang, 0.0) + weight

    if seed_tracks:
        for tr in seed_tracks:
            title = tr.get("title") or ""
            artist = tr.get("artist") or ""
            genre = tr.get("album") or tr.get("genre") or ""
            vx, vy = _safe_vibe_coords(title, artist, genre)
            vx_samples.append(vx)
            vy_samples.append(vy)
            bpm_samples.append(_safe_bpm(title, artist, genre))
            g = _safe_infer_genre(f"{title} {artist}", artist=artist)
            if g:
                genre_counts[g] = genre_counts.get(g, 0.0) + 0.5

    n_v = max(1, len(vx_samples))
    target_vx = round(max(-1.0, min(1.0, sum(vx_samples) / n_v)), 3)
    target_vy = round(max(-1.0, min(1.0, sum(vy_samples) / n_v)), 3)
    target_bpm = round(sum(bpm_samples) / max(1, len(bpm_samples)), 1)

    sorted_genres = sorted(genre_counts.items(), key=lambda kv: kv[1], reverse=True)
    target_genres = [g for g, _ in sorted_genres[:4]] or ["Pop"]
    top_lang = max(lang_counts.items(), key=lambda kv: kv[1])[0] if lang_counts else "Global / English"

    return {
        "seed_artists": artists,
        "target_vibe_x": target_vx,
        "target_vibe_y": target_vy,
        "target_bpm": target_bpm,
        "target_genres": target_genres,
        "language": top_lang,
    }


def score_track_frequency_match(
    track: dict[str, Any],
    freq_profile: dict[str, Any],
    seed_artists_lower: set[str] | None = None,
) -> tuple[float, str]:
    """
    Scores how closely a candidate track matches the user's target frequency profile
    (2D vibe distance + BPM proximity + genre overlap + mild novelty bonus for
    non-seed artists so the mix stays diverse).
    Returns (score_0_to_100, human_readable_reason).
    """
    title = track.get("title") or ""
    artist = track.get("artist") or ""
    genre = track.get("genre") or track.get("album") or _safe_infer_genre(f"{title} {artist}", artist=artist)

    vx, vy = _safe_vibe_coords(title, artist, genre)
    track_bpm = _safe_bpm(title, artist, genre)

    tvx = float(freq_profile.get("target_vibe_x", 0.0))
    tvy = float(freq_profile.get("target_vibe_y", 0.0))
    tbpm = float(freq_profile.get("target_bpm", 100.0))
    target_genres = {g.lower() for g in (freq_profile.get("target_genres") or [])}

    # 1. 2D Vibe similarity in [0, 1]
    vibe_dist = math.sqrt((vx - tvx) ** 2 + (vy - tvy) ** 2)
    vibe_sim = max(0.0, min(1.0, 1.0 - vibe_dist / 2.2))

    # 2. BPM / Tempo proximity in [0, 1]
    bpm_diff = abs(track_bpm - tbpm)
    bpm_prox = max(0.0, min(1.0, 1.0 - min(bpm_diff, 55.0) / 55.0))

    # 3. Genre & Language match
    g_low = genre.lower()
    genre_m = 1.0 if any(tg in g_low or g_low in tg for tg in target_genres) else 0.0

    target_lang = (freq_profile.get("language") or "").lower()
    track_lang = ap.detect_language_scene([title, artist, genre]).lower()
    lang_m = 1.0 if (not target_lang or target_lang == track_lang or "global" in target_lang) else 0.0

    # 4. Novelty & studio quality
    seed_set = seed_artists_lower or set()
    art_low = artist.strip().lower()
    is_seed_artist = any(s in art_low or art_low in s for s in seed_set if s)
    is_new = 0.0 if is_seed_artist else 1.0

    t_low = title.lower()
    studio_q = 1.0 if ("official" in t_low or "topic" in t_low or track.get("is_online")) else 0.7

    features = {
        "vibe_similarity": vibe_sim,
        "bpm_proximity": bpm_prox,
        "genre_match": genre_m,
        "language_match": lang_m,
        "is_new_artist": is_new,
        "studio_quality": studio_q,
    }
    total = vr.score_features(features)
    reason = f"🎧 {int(round(track_bpm))} BPM · Frequency Match" if bpm_diff <= 18 else f"✨ {genre} Vibe Match"
    return total, reason


def _fetch_artist_seed_and_rd(artist: str, per_artist_limit: int = 10) -> tuple[list[dict], list[dict]]:
    """
    Fault-isolated per-artist fetcher:
      1. Searches YouTube for `<artist> official audio` to get anchor tracks.
      2. Extracts YouTube RD Radio (`list=RD<vid>`) from the top anchor to discover
         acoustically related tracks by other artists.
    Never raises.
    """
    rec = _get_rec_helpers()
    anchors: list[dict] = []
    rd_peers: list[dict] = []

    try:
        items = dl.search_youtube(f"{artist} official audio", limit=5) or []
        seen_v: set[str] = set()
        seen_f: set[str] = set()
        filtered = rec._filter_yt_results(items, seen_v, seen_f)
        for item in filtered[:4]:
            vid = item.get("id") or item.get("video_id")
            if not vid:
                continue
            anchors.append(
                rec._build_yt_track(
                    vid,
                    item.get("title", ""),
                    item.get("artist") or artist,
                    item.get("duration") or 0,
                    item.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                )
            )
    except Exception:
        return anchors, rd_peers

    if anchors:
        top_vid = anchors[0].get("video_id", "")
        if top_vid:
            try:
                import yt_dlp
                ydl_opts = dl.get_youtube_base_opts()
                ydl_opts.update({
                    "quiet": True,
                    "extract_flat": True,
                    "skip_download": True,
                    "playlist_items": f"1-{per_artist_limit + 6}",
                    "socket_timeout": 5,
                })
                rd_url = f"https://www.youtube.com/watch?v={top_vid}&list=RD{top_vid}"
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(rd_url, download=False) or {}
                    entries = info.get("entries") or []
                    seen_v = {a["video_id"] for a in anchors if a.get("video_id")}
                    seen_f = set()
                    filtered_rd = rec._filter_yt_results(entries, seen_v, seen_f)
                    for e in filtered_rd[:per_artist_limit]:
                        vid = e.get("id") or e.get("video_id")
                        if not vid:
                            continue
                        rd_peers.append(
                            rec._build_yt_track(
                                vid,
                                e.get("title", ""),
                                e.get("uploader") or e.get("channel") or artist,
                                e.get("duration") or 0,
                                f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                            )
                        )
            except Exception:
                pass

    return anchors, rd_peers


def _fetch_genre_vibe_peers(artist: str, genre: str, limit: int = 8) -> list[dict]:
    """Fallback vector search for tracks similar in genre/mood to the seed artist."""
    rec = _get_rec_helpers()
    peers: list[dict] = []
    try:
        query = f"songs like {artist} {genre} official audio".strip()
        items = dl.search_youtube(query, limit=limit) or []
        filtered = rec._filter_yt_results(items, set(), set())
        for item in filtered:
            vid = item.get("id") or item.get("video_id")
            if not vid:
                continue
            peers.append(
                rec._build_yt_track(
                    vid,
                    item.get("title", ""),
                    item.get("artist") or "YouTube",
                    item.get("duration") or 0,
                    item.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    genre,
                )
            )
    except Exception:
        pass
    return peers


def _cache_key_for_seeds(seed_artists: list[str], prefix: str = "freq_match") -> str:
    joined = "|".join(a.lower() for a in sorted(seed_artists))
    digest = hashlib.md5(joined.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def discover_frequency_matched_tracks(
    seed_artists: list[str],
    count: int = 15,
    exclude_ids: set[str] | None = None,
    local_tracks: list[dict[str, Any]] | None = None,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """
    Discovers a frequency-matched mix from the user's picked singers:
      - Profiles every picked singer (even custom/non-preset artists) via `artist_profiler`.
      - Clusters diverse singers into 1–3 cohesive vibe clusters (`vibe_clusterer`)
        so opposite tastes are never averaged together.
      - Fetches YouTube anchor + RD radio + similar-vibe peers in bounded parallel threads.
      - Scores each candidate against its best-matching cluster, enforces artist diversity
        (max 2 tracks per artist), and round-robin interleaves across clusters.
    """
    artists = taste_seeds.normalize_artist_list(seed_artists)
    if not artists:
        return []

    exclude_set = set(exclude_ids or set())
    cache_key = _cache_key_for_seeds(artists, prefix="freq_match")

    if not force_refresh:
        try:
            cached = db.get_dashboard_shelf_cache(cache_key, max_age_seconds=3600.0)
            if isinstance(cached, list) and cached:
                return [t for t in cached if t.get("id") not in exclude_set][:count]
        except Exception:
            pass

    profiles = ap.profile_artists_batch(artists)
    clusters = vc.cluster_artist_profiles(profiles, max_clusters=3)

    all_anchors: list[dict[str, Any]] = []
    all_peers: list[dict[str, Any]] = []

    # Parallel bounded discovery across top 4 seed artists
    target_artists = artists[:4]
    with ThreadPoolExecutor(max_workers=min(4, len(target_artists))) as pool:
        futures = {pool.submit(_fetch_artist_seed_and_rd, art, 10): art for art in target_artists}
        for fut in as_completed(futures, timeout=12):
            try:
                anchors, peers = fut.result()
                all_anchors.extend(anchors)
                all_peers.extend(peers)
            except Exception:
                continue

    # If RD radio yielded few peers, supplement with cluster genre/language query
    if len(all_peers) < count and clusters:
        c0 = clusters[0]
        top_genre = (c0.get("target_genres") or ["Pop"])[0]
        all_peers.extend(_fetch_genre_vibe_peers(c0["artists"][0], top_genre, limit=10))

    # Deduplicate candidates
    seen_ids: set[str] = set(exclude_set)
    candidates: list[dict[str, Any]] = []
    for tr in all_peers + all_anchors + list(local_tracks or []):
        tid = tr.get("id") or ""
        if not tid or tid in seen_ids or tr.get("missing"):
            continue
        seen_ids.add(tid)
        candidates.append(tr)

    if not candidates:
        return []

    seed_artists_lower = {a.lower() for a in artists}
    active_clusters = clusters or [compute_seed_frequency_profile(artists, seed_tracks=all_anchors, profiles=profiles)]

    # Score every candidate against its closest vibe cluster
    cluster_buckets: dict[int, list[tuple[float, dict[str, Any]]]] = {i: [] for i in range(len(active_clusters))}
    for tr in candidates:
        best_c_idx = 0
        best_score = -1.0
        best_reason = "✨ Vibe Match"
        for c_idx, cl in enumerate(active_clusters):
            sc, rsn = score_track_frequency_match(tr, cl, seed_artists_lower)
            if sc > best_score:
                best_score = sc
                best_c_idx = c_idx
                best_reason = rsn
        tr_copy = dict(tr)
        cluster_label = active_clusters[best_c_idx].get("label", "")
        tr_copy["rec_reason"] = f"{best_reason}" if not cluster_label else f"{best_reason} · {cluster_label}"
        tr_copy["freq_score"] = best_score
        cluster_buckets[best_c_idx].append((best_score, tr_copy))

    for b in cluster_buckets.values():
        b.sort(key=lambda pair: pair[0], reverse=True)

    # Round-robin interleave across clusters with max-2-per-artist diversity cap
    result: list[dict[str, Any]] = []
    artist_counts: dict[str, int] = {}
    bucket_iters = {i: 0 for i in range(len(active_clusters))}

    while len(result) < count:
        progressed = False
        for c_idx in range(len(active_clusters)):
            bucket = cluster_buckets[c_idx]
            while bucket_iters[c_idx] < len(bucket):
                _, tr = bucket[bucket_iters[c_idx]]
                bucket_iters[c_idx] += 1
                art_key = (tr.get("artist") or "unknown").strip().lower()
                if artist_counts.get(art_key, 0) >= 2:
                    continue
                artist_counts[art_key] = artist_counts.get(art_key, 0) + 1
                result.append(tr)
                progressed = True
                break
            if len(result) >= count:
                break
        if not progressed:
            break

    online_to_save = [t for t in result if t.get("is_online") and t.get("video_id")]
    if online_to_save:
        try:
            db.upsert_online_tracks_batch(online_to_save)
        except Exception:
            pass

    if result:
        try:
            db.set_dashboard_shelf_cache(cache_key, result)
        except Exception:
            pass

    return result


def discover_new_artists_tracks(
    seed_artists: list[str],
    count: int = 12,
    exclude_ids: set[str] | None = None,
    local_tracks: list[dict[str, Any]] | None = None,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """
    'Discover New Artists' shelf:
      Intentionally EXCLUDES the user's picked `seed_artists` and surfaces fresh
      peer artists via `artist_profiler` related_artists + YouTube RD Radio.
    """
    artists = taste_seeds.normalize_artist_list(seed_artists)
    if not artists:
        return []

    exclude_set = set(exclude_ids or set())
    cache_key = _cache_key_for_seeds(artists, prefix="new_artists")

    if not force_refresh:
        try:
            cached = db.get_dashboard_shelf_cache(cache_key, max_age_seconds=3600.0)
            if isinstance(cached, list) and cached:
                return [t for t in cached if t.get("id") not in exclude_set][:count]
        except Exception:
            pass

    profiles = ap.profile_artists_batch(artists)
    clusters = vc.cluster_artist_profiles(profiles, max_clusters=3)

    seed_lower = {a.lower() for a in artists}
    related_targets: list[str] = []
    seen_rel: set[str] = set(seed_lower)
    for cl in clusters:
        for rel in cl.get("related_artists") or []:
            r_low = rel.strip().lower()
            if r_low and r_low not in seen_rel:
                seen_rel.add(r_low)
                related_targets.append(rel)

    rec = _get_rec_helpers()
    candidates: list[dict[str, Any]] = []
    seen_ids: set[str] = set(exclude_set)

    # Fetch 1-2 clean tracks per related artist (bounded parallel, max 4 artists)
    def _fetch_rel_tracks(rel_name: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        try:
            items = dl.search_youtube(f"{rel_name} official audio", limit=4) or []
            for item in rec._filter_yt_results(items, set(), set())[:3]:
                vid = item.get("id") or item.get("video_id")
                if vid:
                    out.append(rec._build_yt_track(
                        vid,
                        item.get("title", ""),
                        item.get("artist") or rel_name,
                        item.get("duration") or 0,
                        item.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    ))
        except Exception:
            pass
        return out

    if related_targets:
        with ThreadPoolExecutor(max_workers=min(4, len(related_targets[:4]))) as pool:
            futs = [pool.submit(_fetch_rel_tracks, r) for r in related_targets[:4]]
            for fut in as_completed(futs, timeout=10):
                try:
                    for tr in fut.result():
                        tid = tr.get("id") or ""
                        if tid and tid not in seen_ids:
                            seen_ids.add(tid)
                            candidates.append(tr)
                except Exception:
                    continue

    # Supplement with frequency-matched tracks filtered to non-seed artists (plus local fallback)
    if len(candidates) < count:
        freq_pool = discover_frequency_matched_tracks(
            artists, count=count + 6, exclude_ids=exclude_set, local_tracks=local_tracks
        )
        for tr in freq_pool + list(local_tracks or []):
            tid = tr.get("id") or ""
            if not tid or tid in seen_ids or tr.get("missing"):
                continue
            seen_ids.add(tid)
            candidates.append(tr)

    # Strictly exclude picked seed artists
    fresh: list[dict[str, Any]] = []
    artist_counts: dict[str, int] = {}
    freq_profile = compute_seed_frequency_profile(artists, profiles=profiles)

    for tr in candidates:
        art_low = (tr.get("artist") or "").strip().lower()
        if any(s in art_low or art_low in s for s in seed_lower if s):
            continue
        if artist_counts.get(art_low, 0) >= 2:
            continue
        artist_counts[art_low] = artist_counts.get(art_low, 0) + 1
        sc, _ = score_track_frequency_match(tr, freq_profile, seed_lower)
        tr_copy = dict(tr)
        tr_copy["rec_reason"] = "🌟 New Artist For You"
        tr_copy["freq_score"] = sc
        fresh.append(tr_copy)

    fresh.sort(key=lambda t: t.get("freq_score", 0.0), reverse=True)
    result = fresh[:count]

    online_to_save = [t for t in result if t.get("is_online") and t.get("video_id")]
    if online_to_save:
        try:
            db.upsert_online_tracks_batch(online_to_save)
        except Exception:
            pass

    if result:
        try:
            db.set_dashboard_shelf_cache(cache_key, result)
        except Exception:
            pass

    return result
