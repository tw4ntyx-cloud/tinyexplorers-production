"""Email service for Tiny Explorers API.

Sends the automated emails via Resend, using the approved Tiny Explorers email
design system (backend/email_templates/):
- newsletter welcome (with signed unsubscribe link + one-click headers)
- Enrollment Inquiry: parent confirmation + staff notification
- General Inquiry: parent confirmation + staff notification
- Admissions Request: parent confirmation + staff notification

Every email has an HTML and a plain-text part. Staff notifications set
Reply-To to the family's address. Sending never blocks or fails a request:
the submission is already saved. Form emails are best-effort; the newsletter
welcome is tracked and retried idempotently by server.py (see
deliver_newsletter_welcome).
"""

import asyncio
import logging
import os
from typing import Any, Callable, Dict, Mapping, Optional, Tuple
from urllib.parse import quote

import httpx
import resend

import email_templates
from email_templates import RenderedEmail

logger = logging.getLogger(__name__)

# Initialize Resend client
RESEND_API_KEY = os.environ.get("RESEND_API_KEY")
# Canonical staff notification recipient / sender identity for this deployment.
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "hello@tinyexplorersbda.com")
FROM_EMAIL = os.environ.get("FROM_EMAIL", "hello@tinyexplorersbda.com")
# Public website used in email links. Defaults to the current GitHub Pages
# staging deployment so links work during pre-launch testing; set to
# https://tinyexplorersbda.com in production once that domain is live.
WEBSITE_URL = os.environ.get("WEBSITE_URL", "https://tw4ntyx-cloud.github.io/tinyexplorers-production").rstrip("/")

# The Resend SDK makes blocking HTTP calls with no timeout. Each send runs in a
# worker thread (so it never blocks the event loop) and the request stops
# waiting after this many seconds; the submission is already persisted by then.
EMAIL_SEND_TIMEOUT_SECONDS = float(os.environ.get("EMAIL_SEND_TIMEOUT_SECONDS", "10"))

# The newsletter welcome is sent with a direct HTTPS call to Resend instead of the
# SDK, so it has a real network timeout and an Idempotency-Key (see
# deliver_newsletter_welcome). Total time allowed for one attempt:
RESEND_EMAILS_URL = "https://api.resend.com/emails"
WELCOME_SEND_TIMEOUT_SECONDS = float(os.environ.get("WELCOME_SEND_TIMEOUT_SECONDS", "15"))

# Public backend URL, used for the one-click unsubscribe endpoint in email headers
# (RFC 8058). Not derived from request headers, so it cannot be spoofed.
API_PUBLIC_URL = os.environ.get("API_PUBLIC_URL", "https://tinyexplorers-production-784723417768.us-east1.run.app").rstrip("/")

BRAND_NAME = "Tiny Explorers Nursery & Preschool"
BRAND_TAGLINE = "Where Learning Blossoms, and Adventures Begin."
CONTACT_EMAIL = "hello@tinyexplorersbda.com"


def _one_line(value: str) -> str:
    """User-supplied text placed in an email subject: no line breaks, bounded length."""
    return " ".join(str(value).split())[:120]


def _mask_email(address: str) -> str:
    """Keep logs useful for support without writing full addresses (PII)."""
    local, _, domain = (address or "").partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def _from_header() -> str:
    """'Tiny Explorers <hello@…>' (design spec), unless FROM_EMAIL already has a display name."""
    return FROM_EMAIL if "<" in FROM_EMAIL else f"Tiny Explorers <{FROM_EMAIL}>"


if RESEND_API_KEY:
    resend.api_key = RESEND_API_KEY
else:
    logger.warning("RESEND_API_KEY is not configured. Email sending has been disabled.")


def unsubscribe_page_url(token: str) -> str:
    return f"{WEBSITE_URL}/unsubscribe?token={quote(token, safe='')}"


def newsletter_welcome_content(unsubscribe_token: Optional[str], email: str = "") -> Dict[str, Any]:
    """Subject, HTML, plain text and headers of the newsletter welcome email."""
    if unsubscribe_token:
        unsub_url = unsubscribe_page_url(unsubscribe_token)
    else:  # no token (should not happen for new sign-ups): unsubscribing by email still works
        unsub_url = f"mailto:{CONTACT_EMAIL}?subject=Unsubscribe"
    rendered = email_templates.newsletter_welcome(email, WEBSITE_URL, unsub_url)
    headers: Dict[str, str] = {}
    if unsubscribe_token:
        one_click = f"{API_PUBLIC_URL}/api/newsletter/unsubscribe/one-click?token={quote(unsubscribe_token, safe='')}"
        headers = {
            "List-Unsubscribe": f"<{one_click}>, <mailto:{CONTACT_EMAIL}?subject=Unsubscribe>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
    return {"subject": rendered.subject, "html": rendered.html, "text": rendered.text, "headers": headers}


def newsletter_welcome_params(email: str, unsubscribe_token: Optional[str]) -> Dict[str, Any]:
    """The Resend request body of the welcome email. Deterministic for a given
    subscriber, so a retry under the same Idempotency-Key sends the same body."""
    content = newsletter_welcome_content(unsubscribe_token, email)
    params: Dict[str, Any] = {
        "from": _from_header(),
        "to": email,
        "subject": _one_line(content["subject"]),
        "html": content["html"],
        "text": content["text"],
    }
    if content["headers"]:
        params["headers"] = content["headers"]
    return params


async def _post_email(params: Dict[str, Any], idempotency_key: str) -> httpx.Response:
    timeout = httpx.Timeout(WELCOME_SEND_TIMEOUT_SECONDS, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.post(
            RESEND_EMAILS_URL,
            json=params,
            headers={
                "Authorization": f"Bearer {RESEND_API_KEY}",
                "Content-Type": "application/json",
                "Idempotency-Key": idempotency_key,
            },
        )


def _error_name(response: httpx.Response) -> str:
    try:
        return str(response.json().get("name") or "")
    except Exception:  # noqa: BLE001 - body is informational only
        return ""


# Outcomes of one welcome delivery attempt:
#   "sent"           Resend accepted it (or already had, under this Idempotency-Key)
#   "retry"          not confirmed (timeout, network error, 429, 5xx, auth); safe to
#                    retry with the SAME key: Resend sends at most one email per key
#   "failed"         Resend rejected the request itself (e.g. invalid address); not retried
#   "not_configured" no RESEND_API_KEY (local development)
async def deliver_newsletter_welcome(email: str, unsubscribe_token: Optional[str], idempotency_key: str) -> Tuple[str, Optional[str]]:
    """Send the newsletter welcome once. Returns (outcome, detail).

    detail is the Resend email id when sent, otherwise a short error label
    (never the address or the response body). Never raises.
    """
    if not RESEND_API_KEY:
        logger.warning(f"Email disabled (RESEND_API_KEY not set): would send newsletter welcome to {_mask_email(email)}")
        return "not_configured", None
    try:
        params = newsletter_welcome_params(email, unsubscribe_token)
    except Exception as e:  # noqa: BLE001 - a template error must not break the sign-up
        logger.error(f"Newsletter welcome could not be rendered: {type(e).__name__}")
        return "failed", "render_error"
    try:
        response = await asyncio.wait_for(_post_email(params, idempotency_key), timeout=WELCOME_SEND_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, httpx.TimeoutException) as e:
        # Resend may or may not have accepted it; a retry with the same key cannot duplicate it.
        logger.error(f"Newsletter welcome to {_mask_email(email)} not confirmed ({type(e).__name__}); will retry")
        return "retry", type(e).__name__
    except Exception as e:  # noqa: BLE001 - network errors (TLS, connection reset, ...)
        logger.error(f"Newsletter welcome to {_mask_email(email)} not confirmed ({type(e).__name__}); will retry")
        return "retry", type(e).__name__
    status = response.status_code
    if status in (200, 201):
        try:
            email_id = str(response.json().get("id") or "") or None
        except Exception:  # noqa: BLE001
            email_id = None
        logger.info(f"Email sent: newsletter welcome to {_mask_email(email)}")
        return "sent", email_id
    name = _error_name(response)
    if status == 409 and name == "invalid_idempotent_request":
        # This key was already used for an earlier request (with a different body,
        # e.g. after a template change): that request was processed, so do not send again.
        logger.warning(f"Newsletter welcome to {_mask_email(email)} was already processed under its idempotency key")
        return "sent", None
    if status in (401, 403, 409, 429) or status >= 500:
        logger.error(f"Newsletter welcome to {_mask_email(email)} not sent (status={status} {name}); will retry")
        return "retry", f"http_{status}"
    logger.error(f"Newsletter welcome to {_mask_email(email)} rejected by Resend (status={status} {name})")
    return "failed", f"http_{status}"


class EmailService:
    """Blocking Resend calls; always run through _send_off_event_loop."""

    @staticmethod
    def send_rendered(to: str, rendered: RenderedEmail, kind: str, reply_to: Optional[str] = None,
                      headers: Optional[Dict[str, str]] = None):
        if not RESEND_API_KEY:
            logger.warning(f"Email disabled (RESEND_API_KEY not set): would send {kind} to {_mask_email(to)}")
            return None
        params: Dict[str, Any] = {
            "from": _from_header(),
            "to": to,
            "subject": _one_line(rendered.subject),
            "html": rendered.html,
            "text": rendered.text,
        }
        if reply_to:
            params["reply_to"] = reply_to
        if headers:
            params["headers"] = headers
        try:
            result = resend.Emails.send(params)
            logger.info(f"Email sent: {kind} to {_mask_email(to)}")
            return result
        except Exception as e:  # noqa: BLE001 - email is best-effort
            logger.error(f"Failed to send {kind} to {_mask_email(to)}: {type(e).__name__}: {e}")
            return None

    @staticmethod
    def send_form_confirmation(kind: str, submission: Mapping[str, Any]):
        """Parent confirmation for a form submission. kind: enrollment | inquiry | admissions."""
        builder = {
            "enrollment": email_templates.enrollment_confirmation,
            "inquiry": email_templates.inquiry_confirmation,
            "admissions": email_templates.admissions_confirmation,
        }[kind]
        return EmailService.send_rendered(str(submission["email"]), builder(submission), f"{kind} confirmation")

    @staticmethod
    def send_form_staff_notification(kind: str, submission: Mapping[str, Any], reference_id: str):
        """Staff notification for a form submission; Reply-To is the family's address."""
        builder = {
            "enrollment": email_templates.enrollment_staff,
            "inquiry": email_templates.inquiry_staff,
            "admissions": email_templates.admissions_staff,
        }[kind]
        return EmailService.send_rendered(
            ADMIN_EMAIL, builder(submission, reference_id), f"{kind} staff notification (ref {reference_id})",
            reply_to=str(submission["email"]),
        )


async def _send_off_event_loop(send: Callable[..., Any], **kwargs: Any) -> Any:
    """Run a blocking EmailService call in a worker thread, bounded by a timeout.

    Never raises: email is best-effort and must not fail or stall a request
    whose submission has already been saved.
    """
    name = getattr(send, "__name__", "email send")
    try:
        return await asyncio.wait_for(asyncio.to_thread(send, **kwargs), timeout=EMAIL_SEND_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.error(f"Email send timed out after {EMAIL_SEND_TIMEOUT_SECONDS}s ({name}); continuing without waiting")
    except Exception as e:  # noqa: BLE001 - last-resort guard, e.g. a template error
        logger.error(f"Unexpected email error in {name}: {type(e).__name__}: {e}")
    return None


async def send_form_confirmation(kind: str, submission: Mapping[str, Any]):
    return await _send_off_event_loop(EmailService.send_form_confirmation, kind=kind, submission=submission)


async def send_form_staff_notification(kind: str, submission: Mapping[str, Any], reference_id: str):
    return await _send_off_event_loop(
        EmailService.send_form_staff_notification, kind=kind, submission=submission, reference_id=reference_id
    )
