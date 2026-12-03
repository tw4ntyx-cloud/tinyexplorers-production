"""Email service for Tiny Explorers API.

Handles sending transactional emails via Resend.
Supports:
- Parent confirmation emails after enrollment/inquiry
- Admin notification emails
- Newsletter welcome emails
"""

import asyncio
import html
import os
import logging
from typing import Any, Callable, Dict, Optional
from urllib.parse import quote
import resend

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


def _one_line(value: str) -> str:
    """User-supplied text placed in an email subject: no line breaks, bounded length."""
    return " ".join(str(value).split())[:120]


def _mask_email(address: str) -> str:
    """Keep logs useful for support without writing full addresses (PII)."""
    local, _, domain = (address or "").partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


if RESEND_API_KEY:
    resend.api_key = RESEND_API_KEY
else:
    logger.warning("RESEND_API_KEY is not configured. Email sending has been disabled.")


# Public backend URL, used for the one-click unsubscribe endpoint in email headers
# (RFC 8058). Not derived from request headers, so it cannot be spoofed.
API_PUBLIC_URL = os.environ.get("API_PUBLIC_URL", "https://tinyexplorers-production-784723417768.us-east1.run.app").rstrip("/")

BRAND_NAME = "Tiny Explorers Nursery & Preschool"
BRAND_TAGLINE = "Where Learning Blossoms, and Adventures Begin."
CONTACT_EMAIL = "hello@tinyexplorersbda.com"


def unsubscribe_page_url(token: str) -> str:
    return f"{WEBSITE_URL}/unsubscribe?token={quote(token, safe='')}"


def newsletter_welcome_content(unsubscribe_token: Optional[str]) -> Dict[str, Any]:
    """Subject, HTML, plain text and headers of the newsletter welcome email.

    Email-safe markup: table layout, inline styles, system fonts, no images, no
    scripts. Uses only facts already published on the website.
    """
    subject = "Welcome to Tiny Explorers updates"
    unsub_url = unsubscribe_page_url(unsubscribe_token) if unsubscribe_token else None
    links = [
        ("Our philosophy", f"{WEBSITE_URL}/philosophy"),
        ("Wellness & care", f"{WEBSITE_URL}/wellness"),
        ("Adventures & field trips", f"{WEBSITE_URL}/adventures"),
    ]
    topics = [
        "Open house dates and special events",
        "Thoughtful parenting essays and tips",
        "Insights into our philosophy and approach",
        "Community updates and milestones",
    ]
    ink, muted, orange, deep_orange, cream = "#1F1F1F", "#5B5753", "#FF6B2C", "#C2410C", "#FFF7EE"
    font = "Helvetica, Arial, sans-serif"
    esc = html.escape
    topic_rows = "".join(
        f'<tr><td valign="top" style="padding:0 10px 10px 0;width:14px;">'
        f'<div style="width:8px;height:8px;margin-top:8px;border-radius:4px;background:{orange};"></div></td>'
        f'<td style="padding:0 0 10px 0;font:16px/1.55 {font};color:{ink};">{esc(t)}</td></tr>'
        for t in topics
    )
    link_cells = " &nbsp;&middot;&nbsp; ".join(
        f'<a href="{esc(url)}" style="color:{deep_orange};text-decoration:underline;font-weight:bold;">{esc(label)}</a>'
        for label, url in links
    )
    unsubscribe_html = (
        f'<a href="{esc(unsub_url)}" style="color:{ink};text-decoration:underline;font-weight:bold;">Unsubscribe</a>'
        f' at any time, or email <a href="mailto:{CONTACT_EMAIL}?subject=Unsubscribe" style="color:{ink};text-decoration:underline;">{CONTACT_EMAIL}</a>.'
        if unsub_url else
        f'To unsubscribe, reply to this email or write to <a href="mailto:{CONTACT_EMAIL}?subject=Unsubscribe" style="color:{ink};text-decoration:underline;">{CONTACT_EMAIL}</a>.'
    )
    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>{esc(subject)}</title>
</head>
<body style="margin:0;padding:0;background:{cream};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">Thank you for joining us. Here's what you can look forward to.</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{cream};">
<tr><td align="center" style="padding:32px 16px;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;">
    <tr><td style="padding:0 8px 20px 8px;">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
        <td valign="middle" style="padding-right:12px;"><div style="width:40px;height:40px;border-radius:20px;background:{orange};"></div></td>
        <td valign="middle" style="font:bold 18px/1.2 {font};color:{ink};">{esc(BRAND_NAME)}<br>
          <span style="font:italic 13px/1.4 {font};color:{deep_orange};">{esc(BRAND_TAGLINE)}</span></td>
      </tr></table>
    </td></tr>
    <tr><td style="background:#FFFFFF;border-radius:20px;padding:36px 32px;">
      <p style="margin:0 0 8px 0;font:bold 12px/1.4 {font};letter-spacing:2px;text-transform:uppercase;color:{deep_orange};">Welcome</p>
      <h1 style="margin:0 0 16px 0;font:bold 28px/1.25 {font};color:{ink};">You're part of our community.</h1>
      <p style="margin:0 0 24px 0;font:16px/1.6 {font};color:{muted};">Thank you for subscribing to Tiny Explorers updates. We're thrilled to stay connected with you. Here's what you'll hear about from us:</p>
      <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 28px 0;">{topic_rows}</table>
      <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 28px 0;"><tr>
        <td style="border-radius:999px;background:{ink};">
          <a href="{esc(WEBSITE_URL)}" style="display:inline-block;padding:14px 28px;font:bold 15px/1.2 {font};color:#FFFFFF;text-decoration:none;border-radius:999px;">Visit our website</a>
        </td></tr></table>
      <p style="margin:0;font:14px/1.7 {font};color:{muted};">Explore: {link_cells}</p>
    </td></tr>
    <tr><td style="padding:24px 8px 0 8px;font:13px/1.6 {font};color:{muted};">
      <p style="margin:0 0 10px 0;">You're receiving this because you subscribed on the Tiny Explorers website. {unsubscribe_html}</p>
      <p style="margin:0;">Tiny Explorers Bermuda Ltd. &middot; Hamilton, Bermuda &middot; <a href="mailto:{CONTACT_EMAIL}" style="color:{muted};text-decoration:underline;">{CONTACT_EMAIL}</a></p>
    </td></tr>
  </table>
</td></tr>
</table>
</body>
</html>"""
    text_lines = [
        BRAND_NAME,
        BRAND_TAGLINE,
        "",
        "Welcome! You're part of our community.",
        "",
        "Thank you for subscribing to Tiny Explorers updates. We're thrilled to stay connected with you.",
        "Here's what you'll hear about from us:",
        *[f"  - {t}" for t in topics],
        "",
        f"Visit our website: {WEBSITE_URL}",
        *[f"{label}: {url}" for label, url in links],
        "",
        "You're receiving this because you subscribed on the Tiny Explorers website.",
        (f"Unsubscribe at any time: {unsub_url}" if unsub_url else f"To unsubscribe, reply to this email or write to {CONTACT_EMAIL}."),
        "",
        f"Tiny Explorers Bermuda Ltd. - Hamilton, Bermuda - {CONTACT_EMAIL}",
    ]
    headers: Dict[str, str] = {}
    if unsubscribe_token:
        one_click = f"{API_PUBLIC_URL}/api/newsletter/unsubscribe/one-click?token={quote(unsubscribe_token, safe='')}"
        headers = {
            "List-Unsubscribe": f"<{one_click}>, <mailto:{CONTACT_EMAIL}?subject=Unsubscribe>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
    return {"subject": subject, "html": html_body, "text": "\n".join(text_lines), "headers": headers}


class EmailService:
    """Wrapper around Resend email service."""

    @staticmethod
    def send_enrollment_confirmation(parent_email: str, parent_name: str, inquiry_id: str, program: str):
        """Send enrollment confirmation email to parent."""
        if not RESEND_API_KEY:
            logger.warning(f"Email disabled: RESEND_API_KEY not set. Would send to {_mask_email(parent_email)}")
            return

        safe_parent_name = html.escape(parent_name)
        safe_program = html.escape(program)

        subject = "Your Tiny Explorers Enrollment Inquiry"
        html_body = f"""
        <html>
          <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1F1F1F; line-height: 1.6;">
            <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
              <h1 style="color: #FF6B2C; font-size: 28px; margin-bottom: 20px;">Thank you for your interest!</h1>

              <p style="font-size: 16px; margin-bottom: 20px;">Hi {safe_parent_name},</p>

              <p style="font-size: 16px; margin-bottom: 20px;">
                We've received your enrollment inquiry for our <strong>{safe_program}</strong> program.
                Your submission ID is <code style="background: #f5f5f5; padding: 4px 8px; border-radius: 4px;">{inquiry_id}</code>.
              </p>
              
              <p style="font-size: 16px; margin-bottom: 20px;">
                Our enrollment team will review your information and reach out within one business day to schedule a tour 
                or answer any questions you may have about Tiny Explorers.
              </p>
              
              <div style="background: #FFF7EE; border-left: 4px solid #FF6B2C; padding: 20px; margin: 30px 0; border-radius: 4px;">
                <p style="margin: 0; font-size: 14px;">
                  <strong>In the meantime:</strong>
                </p>
                <ul style="margin: 10px 0 0 0; padding-left: 20px; font-size: 14px;">
                  <li>Explore our <a href="{WEBSITE_URL}/philosophy" style="color: #FF6B2C; text-decoration: none;">philosophy and approach</a></li>
                  <li>Check out our <a href="{WEBSITE_URL}/#gallery" style="color: #FF6B2C; text-decoration: none;">photo gallery</a></li>
                  <li>Learn about our <a href="{WEBSITE_URL}/wellness" style="color: #FF6B2C; text-decoration: none;">wellness & care practices</a></li>
                </ul>
              </div>
              
              <p style="font-size: 16px; margin-bottom: 20px;">
                If you have any questions, feel free to email us at
                <a href="mailto:hello@tinyexplorersbda.com" style="color: #FF6B2C; text-decoration: none;">hello@tinyexplorersbda.com</a>.
              </p>
              
              <p style="font-size: 16px; margin-bottom: 40px;">
                Looking forward to meeting your family!
              </p>
              
              <p style="border-top: 1px solid #e5e5e5; padding-top: 20px; margin-top: 40px; color: #888; font-size: 12px;">
                Tiny Explorers Bermuda Ltd.<br>
                Hamilton, Bermuda
              </p>
            </div>
          </body>
        </html>
        """

        try:
            email = resend.Emails.send(
                {
                    "from": FROM_EMAIL,
                    "to": parent_email,
                    "subject": subject,
                    "html": html_body,
                }
            )
            logger.info(f"Enrollment confirmation email sent to {_mask_email(parent_email)} (ID: {inquiry_id})")
            return email
        except Exception as e:
            logger.error(f"Failed to send enrollment confirmation to {_mask_email(parent_email)}: {str(e)}")
            return None

    @staticmethod
    def send_enrollment_admin_notification(
        parent_name: str,
        parent_email: str,
        phone: str,
        child_age: str,
        program: str,
        inquiry_id: str,
        submitted_at: str,
    ):
        """Send admin notification when new enrollment inquiry received."""
        if not RESEND_API_KEY:
            logger.warning(f"Email disabled: Would send admin notification for inquiry {inquiry_id}")
            return

        safe_parent_name = html.escape(parent_name)
        safe_parent_email = html.escape(parent_email)
        safe_phone = html.escape(phone) if phone else "Not provided"
        safe_child_age = html.escape(child_age)
        safe_program = html.escape(program)
        safe_submitted_at = html.escape(submitted_at)

        subject = f"New Enrollment Inquiry: {_one_line(parent_name)}"
        html_body = f"""
        <html>
          <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1F1F1F; line-height: 1.6;">
            <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
              <h1 style="color: #22C55E; font-size: 24px; margin-bottom: 20px;">🌱 New Enrollment Inquiry</h1>

              <div style="background: #f9f9f9; padding: 20px; border-radius: 8px; margin-bottom: 20px;">
                <p style="margin: 0 0 15px 0;"><strong>Inquiry ID:</strong> {inquiry_id}</p>
                <p style="margin: 0 0 15px 0;"><strong>Submitted:</strong> {safe_submitted_at}</p>
                <p style="margin: 0 0 15px 0;"><strong>Parent Name:</strong> {safe_parent_name}</p>
                <p style="margin: 0 0 15px 0;"><strong>Email:</strong> <a href="mailto:{safe_parent_email}" style="color: #FF6B2C;">{safe_parent_email}</a></p>
                <p style="margin: 0 0 15px 0;"><strong>Phone:</strong> {safe_phone}</p>
                <p style="margin: 0 0 15px 0;"><strong>Child Age:</strong> {safe_child_age}</p>
                <p style="margin: 0;"><strong>Program Interest:</strong> {safe_program}</p>
              </div>
            </div>
          </body>
        </html>
        """

        try:
            email = resend.Emails.send(
                {
                    "from": FROM_EMAIL,
                    "to": ADMIN_EMAIL,
                    "subject": subject,
                    "html": html_body,
                }
            )
            logger.info(f"Admin notification sent for inquiry {inquiry_id}")
            return email
        except Exception as e:
            logger.error(f"Failed to send admin notification for inquiry {inquiry_id}: {str(e)}")
            return None


    @staticmethod
    def send_newsletter_welcome(email: str, unsubscribe_token: Optional[str] = None):
        """Send the welcome email to a new (or returning) newsletter subscriber."""
        if not RESEND_API_KEY:
            logger.warning("Email disabled: would send newsletter welcome email (RESEND_API_KEY not set)")
            return

        content = newsletter_welcome_content(unsubscribe_token)
        params: Dict[str, Any] = {
            "from": FROM_EMAIL,
            "to": email,
            "subject": content["subject"],
            "html": content["html"],
            "text": content["text"],
        }
        if content["headers"]:
            params["headers"] = content["headers"]
        try:
            email_result = resend.Emails.send(params)
            logger.info("Newsletter welcome email sent")
            return email_result
        except Exception as e:
            logger.error(f"Failed to send newsletter welcome email: {str(e)}")
            return None

    @staticmethod
    def send_generic_confirmation(parent_email: str, parent_name: str, reference_id: str, context_label: str):
        """Send a parent confirmation for any form submission (inquiry, admissions, etc.)."""
        if not RESEND_API_KEY:
            logger.warning(f"Email disabled: RESEND_API_KEY not set. Would send to {_mask_email(parent_email)}")
            return

        safe_parent_name = html.escape(parent_name)

        subject = f"We received your {context_label}"
        html_body = f"""
        <html>
          <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1F1F1F; line-height: 1.6;">
            <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
              <h1 style="color: #FF6B2C; font-size: 28px; margin-bottom: 20px;">Thank you, {safe_parent_name}!</h1>
              <p style="font-size: 16px; margin-bottom: 20px;">
                We've received your {context_label}. Your reference ID is
                <code style="background: #f5f5f5; padding: 4px 8px; border-radius: 4px;">{reference_id}</code>.
              </p>
              <p style="font-size: 16px; margin-bottom: 20px;">
                Our team will be in touch within one business day.
              </p>
              <p style="font-size: 14px; margin-bottom: 20px;">
                Questions in the meantime? Email us at
                <a href="mailto:hello@tinyexplorersbda.com" style="color: #FF6B2C; text-decoration: none;">hello@tinyexplorersbda.com</a>.
              </p>
              <p style="border-top: 1px solid #e5e5e5; padding-top: 20px; margin-top: 40px; color: #888; font-size: 12px;">
                Tiny Explorers Bermuda Ltd.<br>Hamilton, Bermuda
              </p>
            </div>
          </body>
        </html>
        """

        try:
            email = resend.Emails.send(
                {
                    "from": FROM_EMAIL,
                    "to": parent_email,
                    "subject": subject,
                    "html": html_body,
                }
            )
            logger.info(f"Confirmation email sent to {_mask_email(parent_email)} (ref: {reference_id})")
            return email
        except Exception as e:
            logger.error(f"Failed to send confirmation to {_mask_email(parent_email)}: {str(e)}")
            return None

    @staticmethod
    def send_generic_admin_notification(subject_line: str, heading: str, fields: dict, reference_id: str):
        """Send an admin notification for any form submission, rendering `fields` as a detail table."""
        if not RESEND_API_KEY:
            logger.warning(f"Email disabled: Would send admin notification for {reference_id}")
            return

        rows = "".join(
            f'<p style="margin: 0 0 15px 0;"><strong>{html.escape(str(label))}:</strong> '
            f'{html.escape(str(value)) if value else "Not provided"}</p>'
            for label, value in fields.items()
        )
        html_body = f"""
        <html>
          <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1F1F1F; line-height: 1.6;">
            <div style="max-width: 600px; margin: 0 auto; padding: 40px 20px;">
              <h1 style="color: #22C55E; font-size: 24px; margin-bottom: 20px;">{heading}</h1>
              <div style="background: #f9f9f9; padding: 20px; border-radius: 8px; margin-bottom: 20px;">
                <p style="margin: 0 0 15px 0;"><strong>Reference ID:</strong> {reference_id}</p>
                {rows}
              </div>
            </div>
          </body>
        </html>
        """

        try:
            email = resend.Emails.send(
                {
                    "from": FROM_EMAIL,
                    "to": ADMIN_EMAIL,
                    "subject": _one_line(subject_line),
                    "html": html_body,
                }
            )
            logger.info(f"Admin notification sent for {reference_id}")
            return email
        except Exception as e:
            logger.error(f"Failed to send admin notification for {reference_id}: {str(e)}")
            return None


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
    except Exception as e:  # noqa: BLE001 - EmailService already logs; this is a last-resort guard
        logger.error(f"Unexpected email error in {name}: {e}")
    return None


async def send_enrollment_confirmation(parent_email: str, parent_name: str, inquiry_id: str, program: str):
    return await _send_off_event_loop(
        EmailService.send_enrollment_confirmation,
        parent_email=parent_email,
        parent_name=parent_name,
        inquiry_id=inquiry_id,
        program=program,
    )


async def send_enrollment_admin_notification(
    parent_name: str,
    parent_email: str,
    phone: str,
    child_age: str,
    program: str,
    inquiry_id: str,
    submitted_at: str,
):
    return await _send_off_event_loop(
        EmailService.send_enrollment_admin_notification,
        parent_name=parent_name,
        parent_email=parent_email,
        phone=phone,
        child_age=child_age,
        program=program,
        inquiry_id=inquiry_id,
        submitted_at=submitted_at,
    )


async def send_newsletter_welcome(email: str, unsubscribe_token: Optional[str] = None):
    return await _send_off_event_loop(
        EmailService.send_newsletter_welcome, email=email, unsubscribe_token=unsubscribe_token
    )


async def send_generic_confirmation(parent_email: str, parent_name: str, reference_id: str, context_label: str):
    return await _send_off_event_loop(
        EmailService.send_generic_confirmation,
        parent_email=parent_email,
        parent_name=parent_name,
        reference_id=reference_id,
        context_label=context_label,
    )


async def send_generic_admin_notification(subject_line: str, heading: str, fields: dict, reference_id: str):
    return await _send_off_event_loop(
        EmailService.send_generic_admin_notification,
        subject_line=subject_line,
        heading=heading,
        fields=fields,
        reference_id=reference_id,
    )
