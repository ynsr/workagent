"""Single-user authentication for `workagent serve` web UI.

Credentials live in `config.json` under the `auth` key:
    {
      "auth": {
        "username": "admin",
        "password": "...",        // plaintext or use password_hash
        "password_hash": "...",   // optional: pbkdf2_sha256$<salt_hex>$<hash_hex>
        "secret": "..."           // auto-generated HMAC signing secret
      }
    }

When `auth.username` and a password (`password` or `password_hash`) are both
configured, all `/api/*` endpoints (except `/api/auth/{status,login,logout}`)
require a valid signed session token (HttpOnly cookie `workagent_session` or
`Authorization: Bearer <token>`). Tokens expire after 60 days.
When unconfigured, authentication is disabled for backward compatibility.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import secrets
import threading
import time
from typing import Any

from . import store

TOKEN_TTL_SECONDS = 60 * 24 * 60 * 60  # 60 days
COOKIE_NAME = "workagent_session"
AUTH_EXEMPT_PATHS = frozenset({
    "/api/auth/status",
    "/api/auth/login",
    "/api/auth/logout",
})
_PBKDF2_ITERATIONS = 200_000


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes | None:
    try:
        pad = "=" * (-len(text) % 4)
        return base64.urlsafe_b64decode((text + pad).encode("ascii"))
    except Exception:
        return None


def auth_config(cfg: dict | None = None) -> dict[str, Any]:
    raw = (cfg if cfg is not None else store.load_config()).get("auth")
    return raw if isinstance(raw, dict) else {}


def _configured_credentials(cfg: dict | None = None) -> tuple[str, str, str]:
    auth = auth_config(cfg)
    username = str(auth.get("username") or "").strip()
    password = str(auth.get("password") or "")
    password_hash = str(auth.get("password_hash") or "").strip()
    return username, password, password_hash


def is_auth_enabled(cfg: dict | None = None) -> bool:
    username, password, password_hash = _configured_credentials(cfg)
    return bool(username and (password or password_hash))


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt_bytes = salt if salt is not None else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt_bytes, _PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${salt_bytes.hex()}${dk.hex()}"


def _verify_password_hash(password: str, stored_hash: str) -> bool:
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS,
    )
    return hmac.compare_digest(dk, expected)


def verify_credentials(username: str, password: str, cfg: dict | None = None) -> bool:
    cfg_user, cfg_pw, cfg_hash = _configured_credentials(cfg)
    if not cfg_user or not (cfg_pw or cfg_hash):
        return False
    user_ok = hmac.compare_digest(username.strip().encode("utf-8"), cfg_user.encode("utf-8"))
    if cfg_hash:
        pw_ok = _verify_password_hash(password, cfg_hash)
    else:
        pw_ok = hmac.compare_digest(password.encode("utf-8"), cfg_pw.encode("utf-8"))
    return user_ok and pw_ok


_SECRET_LOCK = threading.Lock()


class LoginRateLimiter:
    """Per-client-IP exponential backoff rate limiter for failed logins."""

    def __init__(
        self,
        *,
        max_attempts: int = 5,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 300.0,
    ) -> None:
        self._max_attempts = max_attempts
        self._base_backoff = base_backoff_seconds
        self._max_backoff = max_backoff_seconds
        self._lock = threading.Lock()
        self._state: dict[str, tuple[int, float]] = {}

    def check(self, client_ip: str, now: float | None = None) -> int | None:
        """Return Retry-After seconds if blocked, else None."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            entry = self._state.get(client_ip)
            if entry is None:
                return None
            _, locked_until = entry
            if ts < locked_until:
                return max(1, int(math.ceil(locked_until - ts)))
            return None

    def record_failure(self, client_ip: str, now: float | None = None) -> None:
        """Record a failed login attempt and apply exponential backoff past threshold."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            failures, _ = self._state.get(client_ip, (0, 0.0))
            failures += 1
            locked_until = 0.0
            if failures >= self._max_attempts:
                exponent = failures - self._max_attempts
                delay = min(self._max_backoff, self._base_backoff * (2 ** exponent))
                locked_until = ts + delay
            self._state[client_ip] = (failures, locked_until)

    def record_success(self, client_ip: str) -> None:
        """Clear failure history for a client IP after successful login."""
        with self._lock:
            self._state.pop(client_ip, None)


def _ensure_secret(cfg: dict | None = None) -> tuple[str, dict]:
    if cfg is not None:
        auth = cfg.get("auth")
        if not isinstance(auth, dict):
            auth = {}
            cfg["auth"] = auth
        secret = str(auth.get("secret") or "").strip()
        if not secret:
            secret = secrets.token_hex(32)
            auth["secret"] = secret
        return secret, cfg

    with _SECRET_LOCK:
        loaded = store.load_config()
        auth = loaded.get("auth")
        if not isinstance(auth, dict):
            auth = {}
            loaded["auth"] = auth
        secret = str(auth.get("secret") or "").strip()
        if not secret:
            secret = secrets.token_hex(32)
            auth["secret"] = secret
            store.save_config(loaded)
        return secret, loaded


def _signing_key(cfg: dict | None = None) -> bytes:
    secret, loaded = _ensure_secret(cfg)
    username, password, password_hash = _configured_credentials(loaded)
    pw_material = password_hash or password
    return hashlib.sha256(f"{secret}:{username}:{pw_material}".encode("utf-8")).digest()


def create_token(
    username: str,
    cfg: dict | None = None,
    now: int | None = None,
) -> tuple[str, int]:
    ts = int(now if now is not None else time.time())
    exp = ts + TOKEN_TTL_SECONDS
    payload = {"sub": username, "iat": ts, "exp": exp}
    payload_b64 = _b64u_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(_signing_key(cfg), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64u_encode(sig)}", exp


def verify_token(
    token: str,
    cfg: dict | None = None,
    now: int | None = None,
) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    loaded = cfg if cfg is not None else store.load_config()
    if not is_auth_enabled(loaded):
        return None
    if not str(auth_config(loaded).get("secret") or "").strip():
        return None
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(
        _signing_key(loaded), payload_b64.encode("ascii"), hashlib.sha256,
    ).digest()
    actual_sig = _b64u_decode(sig_b64)
    if actual_sig is None or not hmac.compare_digest(actual_sig, expected_sig):
        return None
    raw_payload = _b64u_decode(payload_b64)
    if raw_payload is None:
        return None
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    ts = int(now if now is not None else time.time())
    exp = payload.get("exp")
    sub = payload.get("sub")
    cfg_user, _, _ = _configured_credentials(loaded)
    if isinstance(exp, bool) or not isinstance(exp, int) or exp <= ts:
        return None
    if not isinstance(sub, str) or not hmac.compare_digest(sub.encode("utf-8"), cfg_user.encode("utf-8")):
        return None
    return payload


def extract_token(request: Any) -> str | None:
    cookie_val = request.cookies.get(COOKIE_NAME)
    if cookie_val:
        return str(cookie_val)
    auth_header = str(request.headers.get("authorization") or "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return None
