"""Server-side Resend Contacts/Segments integration for the newsletter mailing list.

This module is the ONLY place that manages newsletter contacts in Resend. It
runs on the backend only, uses the existing RESEND_API_KEY, and never exposes
the key or raw Resend errors to callers outside this process.

Resend's current model (Audiences were renamed Segments in November 2025; the
Audiences API is deprecated):
  * a Contact is a global record keyed by email address, with an
    `unsubscribed` flag that stops Broadcasts reaching that contact;
  * a Segment groups contacts; a Broadcast is sent to one segment.

Endpoints used (as implemented by Resend's official SDK, resend-python 2.54):
  POST  /contacts                                  create {email, unsubscribed, segments:[{id}]}
  PATCH /contacts/{email}                          update {unsubscribed}
  GET   /contacts/{email}                          read (for reconciling unsubscribes)
  POST  /contacts/{email}/segments/{segment_id}    add an existing contact to the segment
  GET   /segments, POST /segments                  find / create the newsletter segment

MongoDB stays the authoritative record. Every function here returns a status
and never raises, so a Resend outage can never lose a valid subscription;
callers record the status and the admin sync endpoint retries later.

Configuration:
  RESEND_API_KEY                   existing secret; needs Contacts access ("Full access" key)
  RESEND_NEWSLETTER_SEGMENT_ID     optional; the segment's ID (not a secret)
  RESEND_NEWSLETTER_SEGMENT_NAME   used to look the segment up when no ID is set
                                   (default "Tiny Explorers Newsletter")
"""
import logging
import os
from typing import Any, Dict, Literal, Optional
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

RESEND_API_BASE = "https://api.resend.com"
DEFAULT_SEGMENT_NAME = "Tiny Explorers Newsletter"
TIMEOUT_SECONDS = float(os.environ.get("RESEND_CONTACTS_TIMEOUT_SECONDS", "10"))

# "unsubscribed_in_resend": the contact opted out in Resend and was deliberately left unchanged.
SyncResult = Literal["synced", "not_configured", "failed", "unsubscribed_in_resend"]

_segment_id_cache: Optional[str] = None
# HTTP status of the last failed segment lookup (401/403 = the key lacks Contacts access).
last_segment_status: Optional[int] = None


def _api_key() -> str:
    return os.environ.get("RESEND_API_KEY", "").strip()


def segment_name() -> str:
    return os.environ.get("RESEND_NEWSLETTER_SEGMENT_NAME", "").strip() or DEFAULT_SEGMENT_NAME


def has_api_key() -> bool:
    return bool(_api_key())


def _reset_cache() -> None:
    """Tests only."""
    global _segment_id_cache
    _segment_id_cache = None


async def _request(method: str, path: str, json: Optional[Dict[str, Any]] = None) -> httpx.Response:
    async with httpx.AsyncClient(base_url=RESEND_API_BASE, timeout=TIMEOUT_SECONDS) as client:
        return await client.request(
            method,
            path,
            json=json,
            headers={"Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json"},
        )


def _log_failure(action: str, response: Optional[httpx.Response] = None, exc: Optional[Exception] = None) -> None:
    # Never log the email address, the API key or the response body.
    if response is not None:
        logger.error("Resend %s failed (status=%s)", action, response.status_code)
    else:
        logger.error("Resend %s failed (%s)", action, type(exc).__name__ if exc else "unknown")


async def get_segment_id(create_if_missing: bool = False) -> Optional[str]:
    """Return the newsletter segment ID: from configuration, else looked up by name.

    Only the admin sync endpoint passes create_if_missing=True, so public
    traffic can never create duplicate segments.
    """
    global _segment_id_cache, last_segment_status
    configured = os.environ.get("RESEND_NEWSLETTER_SEGMENT_ID", "").strip()
    if configured:
        return configured
    if _segment_id_cache:
        return _segment_id_cache
    if not has_api_key():
        return None
    try:
        response = await _request("GET", "/segments")
        if response.status_code != 200:
            last_segment_status = response.status_code
            _log_failure("segment lookup", response)
            return None
        last_segment_status = None
        for segment in response.json().get("data", []):
            if segment.get("name") == segment_name():
                _segment_id_cache = segment.get("id")
                return _segment_id_cache
        if not create_if_missing:
            return None
        created = await _request("POST", "/segments", json={"name": segment_name()})
        if created.status_code not in (200, 201):
            _log_failure("segment creation", created)
            return None
        _segment_id_cache = created.json().get("id")
        logger.info("Created Resend newsletter segment")
        return _segment_id_cache
    except Exception as exc:  # noqa: BLE001 - never re-raised
        _log_failure("segment lookup", exc=exc)
        return None


async def subscribe_contact(email: str, create_segment_if_missing: bool = False, reactivate: bool = True) -> SyncResult:
    """Make `email` a contact in the newsletter segment.

    Idempotent, with no duplicate contacts: an existing contact is updated,
    otherwise it is created.

    reactivate=True (a person deliberately signing up on the website) also
    re-enables a contact that had unsubscribed in Resend. reactivate=False
    (background sync) never does: an opted-out contact is left untouched and
    "unsubscribed_in_resend" is returned so the caller can record the opt-out.
    """
    if not has_api_key():
        return "not_configured"
    segment_id = await get_segment_id(create_if_missing=create_segment_if_missing)
    if not segment_id:
        return "not_configured"
    contact = quote(email, safe="")
    try:
        if not reactivate:
            current = await _request("GET", f"/contacts/{contact}")
            if current.status_code == 200 and current.json().get("unsubscribed"):
                return "unsubscribed_in_resend"
            if current.status_code not in (200, 404):
                _log_failure("contact lookup", current)
                return "failed"
        updated = await _request("PATCH", f"/contacts/{contact}", json={"unsubscribed": False})
        if updated.status_code == 404:
            created = await _request(
                "POST", "/contacts", json={"email": email, "unsubscribed": False, "segments": [{"id": segment_id}]}
            )
            if created.status_code in (200, 201):
                return "synced"
            # Created concurrently by another request: fall through to the update path.
            updated = await _request("PATCH", f"/contacts/{contact}", json={"unsubscribed": False})
        if updated.status_code != 200:
            _log_failure("contact update", updated)
            return "failed"
        added = await _request("POST", f"/contacts/{contact}/segments/{segment_id}")
        if added.status_code in (200, 201, 409):
            return "synced"
        # Some APIs reject adding a member twice; accept if the contact is already in the segment.
        listed = await _request("GET", f"/contacts/{contact}/segments")
        if listed.status_code == 200 and any(s.get("id") == segment_id for s in listed.json().get("data", [])):
            return "synced"
        _log_failure("add contact to segment", added)
        return "failed"
    except Exception as exc:  # noqa: BLE001 - never re-raised
        _log_failure("contact subscribe", exc=exc)
        return "failed"


async def unsubscribe_contact(email: str) -> SyncResult:
    """Mark the contact unsubscribed so no future Broadcast reaches it.

    The contact is kept (not deleted), so Resend also remembers the opt-out.
    A contact that does not exist in Resend counts as synced: nothing can be sent to it.
    """
    if not has_api_key():
        return "not_configured"
    try:
        response = await _request("PATCH", f"/contacts/{quote(email, safe='')}", json={"unsubscribed": True})
        if response.status_code in (200, 404):
            return "synced"
        _log_failure("contact unsubscribe", response)
        return "failed"
    except Exception as exc:  # noqa: BLE001 - never re-raised
        _log_failure("contact unsubscribe", exc=exc)
        return "failed"


async def contact_state(email: str) -> Optional[str]:
    """The contact's state in Resend: "subscribed", "unsubscribed", "missing" (404), or None if unknown (error)."""
    if not has_api_key():
        return None
    try:
        response = await _request("GET", f"/contacts/{quote(email, safe='')}")
        if response.status_code == 404:
            return "missing"
        if response.status_code != 200:
            _log_failure("contact lookup", response)
            return None
        return "unsubscribed" if response.json().get("unsubscribed") else "subscribed"
    except Exception as exc:  # noqa: BLE001 - never re-raised
        _log_failure("contact lookup", exc=exc)
        return None


async def is_unsubscribed_in_resend(email: str) -> Optional[bool]:
    """True/False from Resend's contact record, or None if unknown (missing contact or error).

    Used to bring unsubscribes made through a Broadcast's unsubscribe link back into MongoDB.
    """
    state = await contact_state(email)
    return None if state in (None, "missing") else state == "unsubscribed"


async def diagnose() -> Dict[str, Any]:
    """Can the configured key use Contacts/Segments? Status codes only (401/403 = key lacks access)."""
    result: Dict[str, Any] = {
        "api_key_present": has_api_key(),
        "segment_name": segment_name(),
        "segment_id_configured": bool(os.environ.get("RESEND_NEWSLETTER_SEGMENT_ID", "").strip()),
    }
    if not result["api_key_present"]:
        return result
    try:
        response = await _request("GET", "/segments")
        result["segments_endpoint_status"] = response.status_code
        if response.status_code == 200:
            names = [s.get("name") for s in response.json().get("data", [])]
            result["segment_exists"] = segment_name() in names
    except Exception as exc:  # noqa: BLE001 - never re-raised
        result["segments_endpoint_status"] = type(exc).__name__
    return result

