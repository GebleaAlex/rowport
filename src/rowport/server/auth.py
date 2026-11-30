"""Who may call the server.

Two kinds of caller exist. The host application's backend holds an API key and may do anything.
The browser never sees that key: the backend creates a session and passes on a session token,
which is signed, expires, and opens that one session only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

_PREFIX = "rp1"


def sign_session(secret: str, session_id: str, ttl_seconds: int, *, now: float | None = None) -> tuple[str, int]:
    """A token for ``session_id`` and the time it expires (seconds since the epoch)."""
    expires = int((now if now is not None else time.time()) + ttl_seconds)
    return f"{_PREFIX}.{session_id}.{expires}.{_signature(secret, session_id, expires)}", expires


def verify_session(secret: str, token: str, *, now: float | None = None) -> str | None:
    """The session id a token opens, or ``None`` when it is malformed, forged or expired."""
    if not token.isascii():
        return None
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != _PREFIX:
        return None
    _, session_id, expires_text, signature = parts
    if not expires_text.isdecimal() or len(expires_text) > 12:
        return None
    expires = int(expires_text)
    if not hmac.compare_digest(signature, _signature(secret, session_id, expires)):
        return None
    if expires < (now if now is not None else time.time()):
        return None
    return session_id


def key_matches(candidate: str, keys: frozenset[str]) -> bool:
    """Whether ``candidate`` is one of ``keys``, compared in constant time."""
    return any(hmac.compare_digest(candidate.encode(), key.encode()) for key in keys)


def key_name(key: str) -> str:
    """A short stable name for a key, safe to write to the audit log."""
    return "key:" + hashlib.sha256(key.encode()).hexdigest()[:8]


def sign_webhook(secret: str, body: bytes, *, now: float | None = None) -> dict[str, str]:
    """The headers that prove a webhook body came from this server, and when.

    The signature covers the timestamp, so a captured request cannot be replayed later.
    """
    timestamp = str(int(now if now is not None else time.time()))
    return {"X-Rowport-Timestamp": timestamp, "X-Rowport-Signature": _webhook_signature(secret, timestamp, body)}


def verify_webhook(
    secret: str,
    body: bytes,
    signature: str | None,
    timestamp: str | None,
    *,
    tolerance_seconds: int = 300,
    now: float | None = None,
) -> bool:
    """Whether a received webhook is genuine and recent. For the host's webhook endpoint.

    Pass the raw request body and the ``X-Rowport-Signature`` and ``X-Rowport-Timestamp`` headers.
    In another language: ``signature == 'sha256=' + hex(hmac_sha256(secret, timestamp + '.' + body))``
    and the timestamp is within a few minutes of now.
    """
    if not signature or not timestamp or not timestamp.isdecimal() or not signature.isascii():
        return False
    if abs((now if now is not None else time.time()) - int(timestamp)) > tolerance_seconds:
        return False
    return hmac.compare_digest(signature, _webhook_signature(secret, timestamp, body))


def derive_secret(api_keys: frozenset[str]) -> str:
    """A signing secret every worker computes alike from the API keys, when none is configured.

    Whoever holds an API key can already do everything a session token allows, so deriving the
    token secret from the keys gives nothing away. Without keys the server is in demo mode,
    where nothing is protected to begin with.
    """
    material = "\n".join(sorted(api_keys)) if api_keys else "rowport demo mode"
    return hmac.new(b"rowport session tokens", material.encode(), hashlib.sha256).hexdigest()


def _webhook_signature(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def _signature(secret: str, session_id: str, expires: int) -> str:
    digest = hmac.new(secret.encode(), f"{session_id}.{expires}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
