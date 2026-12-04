"""Regression tests: automated emails must never reference invalid domains,
placeholders or a broken admin dashboard, and must use the configured
WEBSITE_URL / canonical address. Detailed template checks live in
test_email_templates.py.
"""
import os
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("ADMIN_API_KEY", "unit-test-admin-key")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("MONGO_URL", "")

import email_service  # noqa: E402

BROKEN_LINK_MARKERS = ["admin.tinyexplorers.bm", "View in admin dashboard"]
TEST_WEBSITE_URL = "https://staging.example.test/preview"
SUBMISSION = {
    "enrollment": dict(parent_name="Jamie", email="parent@example.com", child_age="3", program="Preschool",
                       created_at="2026-08-28T12:00:00+00:00"),
    "inquiry": dict(parent_name="Robin", email="parent@example.com", child_age="2", message="Hello",
                    created_at="2026-08-28T12:00:00+00:00"),
    "admissions": dict(parent_name="Robin", email="parent@example.com", program="Preschool",
                       created_at="2026-08-28T12:00:00+00:00"),
}


def _captured(send_call, *args):
    """Call an EmailService method with a key set and Resend mocked; return the params."""
    fake_send = MagicMock(return_value={"id": "test"})
    with patch.object(email_service, "RESEND_API_KEY", "dummy-key-for-test"), patch.object(
        email_service, "WEBSITE_URL", TEST_WEBSITE_URL
    ), patch.object(email_service.resend.Emails, "send", fake_send):
        send_call(*args)
    assert fake_send.called, "Resend.Emails.send was not called"
    return fake_send.call_args.args[0]


def _assert_clean(params, parent=True):
    blob = (params["html"] + params["text"]).lower()
    assert "tinyexplorers.bm" not in blob
    assert "555-0100" not in blob and "5550100" not in blob
    for marker in BROKEN_LINK_MARKERS:
        assert marker.lower() not in blob
    if parent:  # staff notices are addressed to hello@ itself
        assert "hello@tinyexplorersbda.com" in params["html"]
    assert "Hamilton, Bermuda" in params["html"]


def test_form_confirmations_use_canonical_email_and_no_invalid_domain():
    for kind, sub in SUBMISSION.items():
        _assert_clean(_captured(email_service.EmailService.send_form_confirmation, kind, sub))


def test_staff_notifications_have_no_invalid_domain_or_broken_admin_links():
    for kind, sub in SUBMISSION.items():
        _assert_clean(_captured(email_service.EmailService.send_form_staff_notification, kind, sub, "ref-1"), parent=False)


def test_newsletter_welcome_links_to_configured_website_without_printing_it():
    with patch.object(email_service, "WEBSITE_URL", TEST_WEBSITE_URL):
        params = email_service.newsletter_welcome_params("subscriber@example.com", "v1.a.SIG")
    _assert_clean(params)
    assert f'href="{TEST_WEBSITE_URL}"' in params["html"]
    assert f"{TEST_WEBSITE_URL}/unsubscribe?token=" in params["html"]
    visible = re.sub(r"<[^>]+>", " ", re.sub(r"<head>.*?</head>", "", params["html"], flags=re.S))
    assert TEST_WEBSITE_URL not in visible
