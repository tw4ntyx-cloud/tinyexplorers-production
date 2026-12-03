"""Signed newsletter unsubscribe tokens.

A token is `v1.<subscriber id>.<signature>`, where the signature is an
HMAC-SHA256 over the subscriber's record id with a server-side key. Properties:

* no database lookup table or stored secret per subscriber is needed, so every
  link ever sent to a subscriber keeps working (also after a resubscription);
* a token reveals no email address; a forged or edited token fails the
  signature check (constant-time comparison);
* the key never leaves the backend.

Key: NEWSLETTER_UNSUBSCRIBE_SECRET if set, otherwise derived (one-way, via
HMAC) from the existing ADMIN_API_KEY, so production needs no new secret.
Rotating either value invalidates links already sent; the welcome email and
every Broadcast also offer unsubscribing by email/Resend, so that is safe.

Tokens without the `v1.` prefix are the earlier random tokens, stored only as
a SHA-256 hash on the record; they are still accepted (see server.py).
"""
import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
from typing import Optional

logger = logging.getLogger(__name__)

PREFIX = "v1"
_ID_PATTERN = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_process_key: Optional[bytes] = None


def _key() -> bytes:
    global _process_key
    explicit = os.environ.get("NEWSLETTER_UNSUBSCRIBE_SECRET", "").strip()
    if explicit:
        return explicit.encode("utf-8")
    admin_key = os.environ.get("ADMIN_API_KEY", "").strip()
    if admin_key:
        return hmac.new(admin_key.encode("utf-8"), b"tiny-explorers/newsletter-unsubscribe/v1", hashlib.sha256).digest()
    if _process_key is None:
        # Local development only: links stop working when the process restarts.
        logger.warning("No NEWSLETTER_UNSUBSCRIBE_SECRET or ADMIN_API_KEY: using a temporary unsubscribe key")
        _process_key = secrets.token_bytes(32)
    return _process_key


def _signature(subscriber_id: str) -> str:
    digest = hmac.new(_key(), f"unsubscribe:{subscriber_id}".encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def make_token(subscriber_id: str) -> str:
    return f"{PREFIX}.{subscriber_id}.{_signature(subscriber_id)}"


def is_signed_token(token: str) -> bool:
    return token.startswith(PREFIX + ".")


def verify_token(token: str) -> Optional[str]:
    """Return the subscriber id for a valid signed token, else None."""
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != PREFIX or not _ID_PATTERN.match(parts[1]):
        return None
    if not hmac.compare_digest(parts[2], _signature(parts[1])):
        return None
    return parts[1]
