"""Email service for Tiny Explorers API.

Sends the automated emails via Resend, using the approved Tiny Explorers email
design system (backend/email_templates/):
- newsletter welcome (with signed unsubscribe link + one-click headers)
- Enrollment Inquiry: parent confirmation + staff notification
- General Inquiry: parent confirmation + staff notification
- Admissions Request: parent confirmation + staff notification

Every email has an HTML and a plain-text part. Staff notifications set
Reply-To to the family's address. Sending never blocks or fails a request:
the submission is already saved, email is best-effort.
"""

import asyncio
import logging
import os
from typing import Any, Callable, Dict, Mapping, Optional
from urllib.parse import quote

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
    def send_newsletter_welcome(email: str, unsubscribe_token: Optional[str] = None):
        """Send the welcome email to a new (or returning) newsletter subscriber."""
        content = newsletter_welcome_content(unsubscribe_token, email)
        rendered = RenderedEmail(content["subject"], "", content["html"], content["text"])
        return EmailService.send_rendered(email, rendered, "newsletter welcome", headers=content["headers"] or None)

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


async def send_newsletter_welcome(email: str, unsubscribe_token: Optional[str] = None):
    return await _send_off_event_loop(
        EmailService.send_newsletter_welcome, email=email, unsubscribe_token=unsubscribe_token
    )


async def send_form_confirmation(kind: str, submission: Mapping[str, Any]):
    return await _send_off_event_loop(EmailService.send_form_confirmation, kind=kind, submission=submission)


async def send_form_staff_notification(kind: str, submission: Mapping[str, Any], reference_id: str):
    return await _send_off_event_loop(
        EmailService.send_form_staff_notification, kind=kind, submission=submission, reference_id=reference_id
    )
