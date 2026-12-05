"""
vibe_clusterer.py — Pure-Python Artist Vibe & Frequency Clustering

Groups a user's picked singers into 1–3 sonically cohesive clusters using
[valence, energy, normalized_bpm] so diverse tastes (e.g., Eminem + Arijit Singh
+ Alan Walker) are never averaged into a mismatched middle ground.

Design principles:
  - 100% pure Python (math + stdlib), zero external ML dependencies.
  - Deterministic initialization (farthest-point / K-Means++) so results are stable.
  - Fast (<0.2ms for up to 12 artists).
"""

from __future__ import annotations

import math
from typing import Any


def _artist_vector(profile: dict[str, Any]) -> tuple[float, float, float]:
    vibe = profile.get("vibe") or [0.0, 0.0]
    vx = float(vibe[0]) if len(vibe) > 0 else 0.0
    vy = float(vibe[1]) if len(vibe) > 1 else 0.0
    bpm = float(profile.get("bpm") or 100.0)
    bpm_norm = max(-1.2, min(1.2, (bpm - 100.0) / 40.0))
    return (vx, vy, bpm_norm)


def _euclid(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _cluster_mood_label(vx: float, vy: float) -> str:
    if vx >= 0.15 and vy >= 0.25:
        return "Upbeat & High-Energy"
    if vx < 0.15 and vy >= 0.25:
        return "Dark Voltage & Rhythm"
    if vx < 0.0 and vy < 0.0:
        return "Chill & Deep"
    return "Warm & Acoustic"


def cluster_artist_profiles(
    profiles: dict[str, dict[str, Any]],
    max_clusters: int = 3,
) -> list[dict[str, Any]]:
    """
    Clusters artist profiles into 1..max_clusters cohesive vibe groups.
    Returns a list of cluster dicts sorted by artist count descending:
      {id, label, language, artists, related_artists, target_vibe_x,
       target_vibe_y, target_bpm, target_genres}
    """
    items = [(name, prof) for name, prof in (profiles or {}).items() if prof]
    if not items:
        return []

    vectors = [_artist_vector(prof) for _, prof in items]
    n = len(items)

    # Check maximum pairwise spread; if all artists share a similar vibe, use 1 cluster
    max_dist = 0.0
    for i in range(n):
        for j in range(i + 1, n):
            d = _euclid(vectors[i], vectors[j])
            if d > max_dist:
                max_dist = d

    if n <= 1 or max_dist < 0.55:
        k = 1
    elif n <= 4:
        k = min(max_clusters, 2)
    else:
        k = min(max_clusters, 3 if max_dist >= 0.9 else 2)

    if k == 1:
        assignments = [0] * n
    else:
        # Deterministic farthest-point seeding (K-Means++ style without randomness)
        centroids: list[tuple[float, float, float]] = [vectors[0]]
        while len(centroids) < k:
            best_idx = 0
            best_d = -1.0
            for idx, vec in enumerate(vectors):
                min_c_dist = min(_euclid(vec, c) for c in centroids)
                if min_c_dist > best_d:
                    best_d = min_c_dist
                    best_idx = idx
            centroids.append(vectors[best_idx])

        assignments = [0] * n
        for _ in range(12):
            changed = False
            for idx, vec in enumerate(vectors):
                nearest = min(range(k), key=lambda c_i: _euclid(vec, centroids[c_i]))
                if assignments[idx] != nearest:
                    assignments[idx] = nearest
                    changed = True
            if not changed:
                break
            # Recompute centroids
            new_centroids: list[tuple[float, float, float]] = []
            for c_i in range(k):
                members = [vectors[idx] for idx, a in enumerate(assignments) if a == c_i]
                if members:
                    m_len = float(len(members))
                    new_centroids.append((
                        sum(m[0] for m in members) / m_len,
                        sum(m[1] for m in members) / m_len,
                        sum(m[2] for m in members) / m_len,
                    ))
                else:
                    new_centroids.append(centroids[c_i])
            centroids = new_centroids

    # Build structured cluster summaries
    groups: dict[int, list[tuple[str, dict[str, Any]]]] = {}
    for idx, c_i in enumerate(assignments):
        groups.setdefault(c_i, []).append(items[idx])

    clusters: list[dict[str, Any]] = []
    for c_idx, members in enumerate(groups.values()):
        vx_avg = round(sum((_artist_vector(p)[0]) for _, p in members) / len(members), 3)
        vy_avg = round(sum((_artist_vector(p)[1]) for _, p in members) / len(members), 3)
        bpm_avg = round(sum(float(p.get("bpm") or 100.0) for _, p in members) / len(members), 1)

        genre_counts: dict[str, int] = {}
        lang_counts: dict[str, int] = {}
        related_pool: list[str] = []
        seen_rel: set[str] = {name.lower() for name, _ in members}

        for _, prof in members:
            for g in prof.get("genres") or []:
                genre_counts[g] = genre_counts.get(g, 0) + 1
            lang = prof.get("language") or "Global / English"
            lang_counts[lang] = lang_counts.get(lang, 0) + 1
            for rel in prof.get("related_artists") or []:
                r_low = rel.lower()
                if r_low not in seen_rel:
                    seen_rel.add(r_low)
                    related_pool.append(rel)

        top_genres = [g for g, _ in sorted(genre_counts.items(), key=lambda x: x[1], reverse=True)[:4]] or ["Pop"]
        top_lang = max(lang_counts.items(), key=lambda x: x[1])[0] if lang_counts else "Global / English"
        mood_label = _cluster_mood_label(vx_avg, vy_avg)

        clusters.append({
            "id": f"cluster_{c_idx}",
            "label": mood_label,
            "language": top_lang,
            "artists": [name for name, _ in members],
            "related_artists": related_pool[:10],
            "target_vibe_x": vx_avg,
            "target_vibe_y": vy_avg,
            "target_bpm": bpm_avg,
            "target_genres": top_genres,
        })

    clusters.sort(key=lambda c: len(c["artists"]), reverse=True)
    return clusters
