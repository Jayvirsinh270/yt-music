"""
auth_service.py — PIN & Passcode Protection for Linus LAN Deployments

Allows securing the Linus instance when exposed on LAN or public networks.
Can be configured via:
  1. Environment variable LINUS_PASSCODE in .env
  2. PBKDF2-hashed passcode in db_store app_state
"""

import hashlib
import hmac
import os
import secrets
import threading
import time
import db_store as db

_SECRET_LOCK = threading.Lock()
_RUNTIME_SECRET_KEY: str | None = None
_PBKDF2_PREFIX = "pbkdf2_sha256$"
_PBKDF2_ITERATIONS = 200_000


def _get_secret_key() -> str:
    """Returns the HMAC signing secret from env, SQLite app_state, or a generated runtime secret."""
    global _RUNTIME_SECRET_KEY
    env_key = os.environ.get("LINUS_SECRET_KEY", "").strip()
    if env_key:
        return env_key

    with _SECRET_LOCK:
        if _RUNTIME_SECRET_KEY:
            return _RUNTIME_SECRET_KEY
        try:
            stored = db.get_app_state("linus_secret_key", "").strip()
            if stored:
                _RUNTIME_SECRET_KEY = stored
                return stored
        except Exception:
            pass

        generated = secrets.token_hex(32)
        try:
            db.set_app_state("linus_secret_key", generated)
        except Exception:
            pass
        _RUNTIME_SECRET_KEY = generated
        return generated


def _hash_passcode(passcode: str) -> str:
    """Hashes a plaintext passcode using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        passcode.encode("utf-8"),
        salt.encode("utf-8"),
        _PBKDF2_ITERATIONS,
    ).hex()
    return f"{_PBKDF2_PREFIX}{salt}${dk}"


def _passcode_fingerprint(stored_passcode: str) -> str:
    """Derives a non-reversible fingerprint so changing the PIN invalidates prior tokens."""
    return hashlib.sha256(stored_passcode.encode("utf-8")).hexdigest()[:24]


def _get_configured_passcode() -> str:
    """Returns the active passcode (or PBKDF2 hash) from environment or db store."""
    env_pin = os.environ.get("LINUS_PASSCODE", "").strip()
    if env_pin:
        return env_pin
    try:
        return db.get_app_state("linus_passcode", "").strip()
    except Exception:
        return ""


def is_auth_required() -> bool:
    """True if a passcode is set and protection is active."""
    return bool(_get_configured_passcode())


def verify_passcode(passcode: str) -> bool:
    """Checks if the entered passcode matches the configured one (PBKDF2 or legacy plaintext)."""
    expected = _get_configured_passcode()
    if not expected:
        return True
    candidate = str(passcode).strip()
    if expected.startswith(_PBKDF2_PREFIX):
        try:
            rest = expected[len(_PBKDF2_PREFIX):]
            salt, expected_dk = rest.split("$", 1)
            candidate_dk = hashlib.pbkdf2_hmac(
                "sha256",
                candidate.encode("utf-8"),
                salt.encode("utf-8"),
                _PBKDF2_ITERATIONS,
            ).hex()
            return hmac.compare_digest(candidate_dk, expected_dk)
        except Exception:
            return False
    return hmac.compare_digest(candidate, expected)


def generate_session_token() -> str:
    """Generates a signed session token valid for 30 days."""
    passcode = _get_configured_passcode()
    fp = _passcode_fingerprint(passcode)
    ts = str(int(time.time()))
    secret_key = _get_secret_key()
    signature = hmac.new(
        secret_key.encode("utf-8"),
        f"{fp}:{ts}".encode("utf-8"),
        hashlib.sha256
    ).hexdigest()
    return f"{ts}:{signature}"


def validate_session_token(token: str) -> bool:
    """Validates if the session token is authentic and unexpired."""
    if not is_auth_required():
        return True
    if not token or ":" not in token:
        return False
    try:
        ts_str, signature = token.split(":", 1)
        ts = int(ts_str)
        now = time.time()
        # Reject future-dated tokens (>60s clock skew) and tokens older than 30 days
        if ts > now + 60 or now - ts > 30 * 86400:
            return False
        passcode = _get_configured_passcode()
        fp = _passcode_fingerprint(passcode)
        secret_key = _get_secret_key()
        expected = hmac.new(
            secret_key.encode("utf-8"),
            f"{fp}:{ts_str}".encode("utf-8"),
            hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(signature, expected)
    except Exception:
        return False


def set_passcode(new_passcode: str, old_passcode: str = "") -> tuple[bool, str]:
    """Sets or updates the passcode stored in the database (stored as PBKDF2-SHA256)."""
    current = _get_configured_passcode()
    if current and not verify_passcode(old_passcode):
        return False, "Incorrect current passcode."

    cleaned = new_passcode.strip()
    stored_value = _hash_passcode(cleaned) if cleaned else ""
    try:
        db.set_app_state("linus_passcode", stored_value)
        return True, "Passcode updated successfully."
    except Exception as e:
        return False, str(e)
