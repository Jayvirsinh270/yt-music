"""
vibe_ranker.py — Tiny Pre-Trained & Online-Learning ML Ranker (<1 KB, Pure Python)

Loads pre-trained baseline weights from `models/vibe_ranker_weights.json`
(536 bytes) as Day-1 priors, and fine-tunes per-user weights online in SQLite
(`app_state`) from real playback events (completions, early skips, dislikes).

Design principles:
  - 100% pure Python (`math`, `json`), zero external ML libraries.
  - Sub-millisecond scoring and online SGD updates; zero browser overhead.
  - Fault-isolated: any missing file or DB error falls back to safe defaults.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import threading
from typing import Any

import db_store as db

_APP_STATE_KEY = "vibe_ranker_user_weights"
_DEFAULT_WEIGHTS_PATH = Path(__file__).resolve().parent / "models" / "vibe_ranker_weights.json"
_FEATURE_NAMES = (
    "vibe_similarity",
    "bpm_proximity",
    "genre_match",
    "language_match",
    "is_new_artist",
    "studio_quality",
)
_FALLBACK_WEIGHTS: dict[str, float] = {
    "vibe_similarity": 2.4,
    "bpm_proximity": 1.6,
    "genre_match": 1.1,
    "language_match": 1.3,
    "is_new_artist": 0.45,
    "studio_quality": 0.75,
}
_FALLBACK_BIAS = -3.8
_LEARNING_RATE = 0.05
_L2_REG = 0.005

_lock = threading.Lock()
_cached_model: dict[str, Any] | None = None


def _sigmoid(z: float) -> float:
    z = max(-20.0, min(20.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def _load_pretrained_prior() -> dict[str, Any]:
    """Loads the tiny pre-trained JSON artifact from `models/vibe_ranker_weights.json`."""
    try:
        if _DEFAULT_WEIGHTS_PATH.exists():
            data = json.loads(_DEFAULT_WEIGHTS_PATH.read_text(encoding="utf-8"))
            w = data.get("weights") or {}
            if isinstance(w, dict) and all(k in w for k in _FEATURE_NAMES):
                return {
                    "weights": {k: float(w[k]) for k in _FEATURE_NAMES},
                    "bias": float(data.get("bias", _FALLBACK_BIAS)),
                    "updates": 0,
                }
    except Exception:
        pass
    return {
        "weights": dict(_FALLBACK_WEIGHTS),
        "bias": _FALLBACK_BIAS,
        "updates": 0,
    }


def get_model() -> dict[str, Any]:
    """Returns the active (pre-trained + online fine-tuned) model weights."""
    global _cached_model
    with _lock:
        if _cached_model is not None:
            return {
                "weights": dict(_cached_model["weights"]),
                "bias": float(_cached_model["bias"]),
                "updates": int(_cached_model.get("updates", 0)),
            }

    prior = _load_pretrained_prior()
    try:
        raw = db.get_app_state(_APP_STATE_KEY, "")
        if raw:
            saved = json.loads(raw)
            if isinstance(saved, dict) and isinstance(saved.get("weights"), dict):
                w = {
                    k: float(saved["weights"].get(k, prior["weights"][k]))
                    for k in _FEATURE_NAMES
                }
                prior = {
                    "weights": w,
                    "bias": float(saved.get("bias", prior["bias"])),
                    "updates": int(saved.get("updates", 0)),
                }
    except Exception:
        pass

    with _lock:
        _cached_model = prior
        return {
            "weights": dict(prior["weights"]),
            "bias": float(prior["bias"]),
            "updates": int(prior.get("updates", 0)),
        }


def reset_model() -> dict[str, Any]:
    """Resets user-specific fine-tuned weights back to the pre-trained prior."""
    global _cached_model
    prior = _load_pretrained_prior()
    with _lock:
        _cached_model = prior
    try:
        db.set_app_state(_APP_STATE_KEY, json.dumps(prior))
    except Exception:
        pass
    return prior


def score_features(features: dict[str, float]) -> float:
    """
    Scores a track feature dict into a 0..100 probability-calibrated rank score.
    Runs in <0.01ms.
    """
    model = get_model()
    w = model["weights"]
    z = model["bias"] + sum(
        float(w.get(k, 0.0)) * max(0.0, min(1.0, float(features.get(k, 0.0))))
        for k in _FEATURE_NAMES
    )
    return round(_sigmoid(z) * 100.0, 2)


def update_online(features: dict[str, float], label: float) -> dict[str, Any]:
    """
    Performs one L2-regularized online SGD step (`label` in [0.0, 1.0])
    and persists updated weights to SQLite `app_state`.
    """
    global _cached_model
    y = max(0.0, min(1.0, float(label)))
    model = get_model()
    w = dict(model["weights"])
    b = float(model["bias"])

    x = {k: max(0.0, min(1.0, float(features.get(k, 0.0)))) for k in _FEATURE_NAMES}
    z = b + sum(w[k] * x[k] for k in _FEATURE_NAMES)
    pred = _sigmoid(z)
    err = y - pred

    b = round(b + _LEARNING_RATE * err, 5)
    for k in _FEATURE_NAMES:
        updated = w[k] + _LEARNING_RATE * (err * x[k] - _L2_REG * w[k])
        # Clamp weights to keep model stable against noisy spikes
        w[k] = round(max(-5.0, min(6.0, updated)), 5)

    new_model = {
        "weights": w,
        "bias": b,
        "updates": int(model.get("updates", 0)) + 1,
    }
    with _lock:
        _cached_model = new_model
    try:
        db.set_app_state(_APP_STATE_KEY, json.dumps(new_model))
    except Exception:
        pass
    return new_model


def record_track_feedback(
    event_type: str,
    completion_rate: float = 0.0,
    track_meta: dict[str, Any] | None = None,
) -> bool:
    """
    Maps a playback event (`play_complete`, `play_partial`, `skip`, `dislike`, `favorite`)
    into an online SGD update when relevant. Returns True if an update ran.
    """
    ev = (event_type or "").strip().lower()
    if ev == "play_complete" or (ev == "play_partial" and completion_rate >= 0.75):
        label = 1.0
    elif ev == "favorite":
        label = 1.0
    elif ev in ("skip", "dislike") and completion_rate < 0.35:
        label = 0.0
    else:
        return False

    meta = track_meta or {}
    title_low = (meta.get("title") or "").lower()
    is_studio = 1.0 if ("official" in title_low or "topic" in title_low or meta.get("is_online")) else 0.7
    features = {
        "vibe_similarity": float(meta.get("vibe_similarity", 0.65)),
        "bpm_proximity": float(meta.get("bpm_proximity", 0.65)),
        "genre_match": float(meta.get("genre_match", 0.6)),
        "language_match": float(meta.get("language_match", 0.7)),
        "is_new_artist": float(meta.get("is_new_artist", 0.5)),
        "studio_quality": is_studio,
    }
    update_online(features, label)
    return True
