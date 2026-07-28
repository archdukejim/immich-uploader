"""Optional shared-password gate.

Set UPLOAD_PASSWORD and the UI asks for it once, then remembers the answer in a
signed cookie. Leave it unset and the app is open to anyone who can reach it.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections import defaultdict

COOKIE_NAME = "immich_uploader_session"

# Login throttling, per client address.
_MAX_ATTEMPTS = 10
_WINDOW_SECONDS = 300
_attempts: dict[str, list[float]] = defaultdict(list)


def _sign(secret: bytes, payload: str) -> str:
    return hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()


def issue_token(secret: bytes, hours: int) -> tuple[str, int]:
    """Return a signed session token and its lifetime in seconds."""
    max_age = max(hours, 1) * 3600
    expires = int(time.time()) + max_age
    payload = str(expires)
    return f"{payload}.{_sign(secret, payload)}", max_age


def token_valid(secret: bytes, token: str | None) -> bool:
    if not token or "." not in token:
        return False
    payload, _, signature = token.rpartition(".")
    if not hmac.compare_digest(signature, _sign(secret, payload)):
        return False
    try:
        return int(payload) > time.time()
    except ValueError:
        return False


def password_matches(expected: str, supplied: str) -> bool:
    return hmac.compare_digest(expected.encode(), supplied.encode())


def throttled(client: str) -> bool:
    """True when this client has failed too many logins recently."""
    now = time.time()
    recent = [stamp for stamp in _attempts[client] if now - stamp < _WINDOW_SECONDS]
    _attempts[client] = recent
    return len(recent) >= _MAX_ATTEMPTS


def record_failure(client: str) -> None:
    _attempts[client].append(time.time())


def clear_failures(client: str) -> None:
    _attempts.pop(client, None)
