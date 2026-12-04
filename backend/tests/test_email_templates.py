"""Automated emails (approved Tiny Explorers email design system).

Renders every live email with synthetic data and checks content, escaping,
plain-text parts, headers and the Resend parameters. Resend is always mocked:
nothing is sent.
"""
import os
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("ADMIN_API_KEY", "unit-test-admin-key")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("MONGO_URL", "")

import email_service  # noqa: E402
import email_templates  # noqa: E402
import newsletter_tokens  # noqa: E402
import server  # noqa: E402

WHEN = "2026-12-03T14:05:00+00:00"
EVIL = '<script>alert("x")</script> & "q"'

FULL = {
    "enrollment": dict(parent_name="Alex Smith", email="alex@example.com", phone="+1 441 000 0000",
                       child_age="2 years", program="Toddlers (18 mo–3 yr)", start_date="September 2027",
                       message="Mild nut allergy.\nSecond line.", created_at=WHEN),
    "inquiry": dict(parent_name="Robin Lee", email="robin@example.com", phone="+1 441 000 0000",
                    child_age="18 months", contact_method="Phone", message="Could we visit?\nThanks!",
                    created_at=WHEN),
    "admissions": dict(parent_name="Olivia Bennett", email="olivia@example.com", connect="Email is best",
                       child_name="Isla", child_age="2 years, 4 months", start_timing="Soon",
                       child_focus="A calm, predictable day.", program="Toddlers (18 mo–3 yr)",
                       interest="Help choosing the next step.", created_at=WHEN),
}
MINIMAL = {
    "enrollment": dict(parent_name="Alex Smith", email="alex@example.com", child_age="3 years",
                       program="Preschool (3–5 yr)", created_at=WHEN),
    "inquiry": dict(parent_name="Robin Lee", email="robin@example.com", child_age="18 months", created_at=WHEN),
    "admissions": dict(parent_name="Olivia Bennett", email="olivia@example.com", program="Preschool (3–5 yr)",
                       created_at=WHEN),
}
CONFIRM = {"enrollment": email_templates.enrollment_confirmation, "inquiry": email_templates.inquiry_confirmation,
           "admissions": email_templates.admissions_confirmation}
STAFF = {"enrollment": email_templates.enrollment_staff, "inquiry": email_templates.inquiry_staff,
         "admissions": email_templates.admissions_staff}
KINDS = list(FULL)


def _welcome(token="v1.abc-123.SIGNATURE", email="subscriber@example.com"):
    return email_service.newsletter_welcome_content(token, email)


def _all_rendered():
    out = [("welcome", _welcome())]
    for kind in KINDS:
        for label, data in (("full", FULL[kind]), ("minimal", MINIMAL[kind])):
            r = CONFIRM[kind](data)
            out.append((f"{kind}-confirm-{label}", {"subject": r.subject, "html": r.html, "text": r.text}))
            r = STAFF[kind](data, "ref-0001")
            out.append((f"{kind}-staff-{label}", {"subject": r.subject, "html": r.html, "text": r.text}))
    return out


ALL = _all_rendered()


def _visible(html):
    body = re.sub(r"<head>.*?</head>", "", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


# ---------------------------------------------------------------- every email


@pytest.mark.parametrize("name,email", ALL, ids=[n for n, _ in ALL])
def test_every_email_is_clean_and_well_formed(name, email):
    html, text = email["html"], email["text"]
    assert email["subject"].strip() and "\n" not in email["subject"]
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert '<html lang="en"' in html and html.rstrip().endswith("</html>")
    assert html.count("<table") == html.count("</table>")
    assert "<script" not in html.lower()
    assert text.strip(), "every email needs a plain-text part"
    blob = (html + "\n" + text).lower()
    for banned in ("tinyexplorers.bm", "admissions@", "enrollment@", "localhost", "127.0.0.1", "555-0100",
                   "admin_api_key", "x-admin-key", "mongodb+srv", "re_", "{{", "}}"):
        assert banned not in blob, f"{banned!r} leaked into {name}"
    for leak in ("None", "undefined", "null", "NaN"):
        assert not re.search(rf"\b{leak}\b", _visible(html)), f"{leak} visible in {name}"
        assert not re.search(rf"\b{leak}\b", text), f"{leak} in text of {name}"
    if "staff" not in name:  # staff notices go to hello@ itself; their footer (per design) omits it
        assert "hello@tinyexplorersbda.com" in html


@pytest.mark.parametrize("name,email", ALL, ids=[n for n, _ in ALL])
def test_images_use_stable_absolute_https_urls_with_alt_text(name, email):
    imgs = re.findall(r"<img\b[^>]*>", email["html"])
    assert imgs
    for tag in imgs:
        src = re.search(r'src="([^"]+)"', tag).group(1)
        assert src.startswith("https://") and "/email-assets/" in src, src
        assert "data:" not in src
        assert re.search(r'\balt="[^"]*"', tag), f"img without alt in {name}: {tag}"
        assert (Path(email_templates.ASSETS_DIR) / src.rsplit("/", 1)[1]).is_file(), src


# ---------------------------------------------------------------- newsletter welcome


def test_welcome_has_html_text_unsubscribe_link_and_one_click_headers():
    token = newsletter_tokens.make_token("rec-123")
    c = _welcome(token, "parent@example.com")
    assert c["subject"] == "Welcome to the Tiny Explorers community"
    page = email_service.unsubscribe_page_url(token)
    assert page.startswith(email_service.WEBSITE_URL + "/unsubscribe?token=")
    assert page.replace("&", "&amp;") in c["html"] or page in c["html"]
    assert f"Unsubscribe: {page}" in c["text"]
    assert "parent@example.com" in c["html"] and "parent@example.com" in c["text"]
    assert newsletter_tokens.verify_token(token) == "rec-123"
    assert "parent@example.com" not in token  # the signed token never carries the address
    lu = c["headers"]["List-Unsubscribe"]
    assert f"{email_service.API_PUBLIC_URL}/api/newsletter/unsubscribe/one-click?token=" in lu
    assert "<mailto:hello@tinyexplorersbda.com?subject=Unsubscribe>" in lu
    assert c["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert os.environ["ADMIN_API_KEY"] not in str(c)


def test_welcome_without_token_still_offers_unsubscribe_by_email_and_never_reads_badly():
    c = email_service.newsletter_welcome_content(None)
    assert c["headers"] == {}
    assert "mailto:hello@tinyexplorersbda.com?subject=Unsubscribe" in c["html"]
    assert " at ." not in c["text"] and " to ." not in c["text"]


def test_welcome_is_sent_to_the_canonical_address_with_html_text_and_headers():
    import asyncio
    import httpx
    from unittest.mock import AsyncMock
    fake = AsyncMock(return_value=httpx.Response(200, json={"id": "x"}))
    with patch.object(email_service, "RESEND_API_KEY", "dummy"), patch.object(email_service, "_post_email", fake):
        outcome = asyncio.run(email_service.deliver_newsletter_welcome("parent@example.com", "v1.abc.SIG", "key-1"))
    assert outcome == ("sent", "x")
    params, key = fake.call_args.args
    assert key == "key-1"
    assert params["to"] == "parent@example.com"
    assert params["from"] == "Tiny Explorers <hello@tinyexplorersbda.com>"
    assert params["html"] and params["text"]
    assert params["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "reply_to" not in params


# ---------------------------------------------------------------- form emails


@pytest.mark.parametrize("kind", KINDS)
def test_confirmation_goes_to_the_family_and_staff_notice_replies_to_them(kind):
    fake = MagicMock(return_value={"id": "x"})
    with patch.object(email_service, "RESEND_API_KEY", "dummy"), patch.object(email_service.resend.Emails, "send", fake):
        email_service.EmailService.send_form_confirmation(kind, FULL[kind])
        email_service.EmailService.send_form_staff_notification(kind, FULL[kind], "ref-9")
    confirm, staff = (c.args[0] for c in fake.call_args_list)
    assert confirm["to"] == FULL[kind]["email"] and "reply_to" not in confirm
    assert staff["to"] == email_service.ADMIN_EMAIL == "hello@tinyexplorersbda.com"
    assert staff["reply_to"] == FULL[kind]["email"]
    for p in (confirm, staff):
        assert p["html"] and p["text"] and "headers" not in p
        assert p["from"] == "Tiny Explorers <hello@tinyexplorersbda.com>"
    assert "ref-9" in staff["html"] and "ref-9" in staff["text"]


def test_sending_is_skipped_without_an_api_key():
    fake = MagicMock()
    with patch.object(email_service, "RESEND_API_KEY", None), patch.object(email_service.resend.Emails, "send", fake):
        assert email_service.EmailService.send_form_confirmation("inquiry", FULL["inquiry"]) is None
    fake.assert_not_called()


@pytest.mark.parametrize("kind", KINDS)
def test_every_submitted_field_appears_in_staff_email(kind):
    r = STAFF[kind](FULL[kind], "ref-1")
    for field, value in FULL[kind].items():
        if field in ("created_at",):
            continue
        for line in value.split("\n"):
            assert line.replace("'", "&#x27;").replace("&", "&amp;") in r.html or line in r.html, (field, line)
            assert line in r.text, (field, line)
    assert "3 December 2026, 10:05 AM AST" in r.text  # Bermuda local time


@pytest.mark.parametrize("kind", KINDS)
def test_optional_rows_disappear_when_empty(kind):
    for builder in (CONFIRM[kind], STAFF[kind]):
        args = (MINIMAL[kind], "ref-1") if builder is STAFF[kind] else (MINIMAL[kind],)
        r = builder(*args)
        for label in ("Phone", "Ideal start date", "Preferred contact method", "Best way to connect",
                      "Start timing", "What matters most", "Next step", "Anything we should know"):
            assert not re.search(rf">\s*{label}\??\s*<", r.html), (kind, label)
            assert f"{label}:" not in r.text and f"{label}?:" not in r.text


def test_inquiry_staff_without_message_says_so():
    r = email_templates.inquiry_staff(MINIMAL["inquiry"], "ref-1")
    assert "No message was included with this inquiry." in r.html


@pytest.mark.parametrize("kind", KINDS)
def test_user_input_is_escaped_everywhere(kind):
    data = {k: (v if k in ("email", "created_at") else f"{v} {EVIL}") for k, v in FULL[kind].items()}
    for r in (CONFIRM[kind](data), STAFF[kind](data, "ref-1")):
        assert "<script" not in r.html
        assert "&lt;script&gt;" in r.html
        assert "\n" not in r.subject and "\r" not in r.subject


def test_header_injection_in_subject_is_flattened():
    data = dict(FULL["inquiry"], parent_name="Robin\r\nBcc: victim@example.com")
    r = email_templates.inquiry_staff(data, "ref-1")
    assert "\r" not in r.subject and "\n" not in r.subject


def test_admissions_confirmation_names_the_child_only_when_given():
    assert "Isla" in email_templates.admissions_confirmation(FULL["admissions"]).html
    assert "your child" in email_templates.admissions_confirmation(MINIMAL["admissions"]).html


def test_no_response_time_promise_or_invented_details():
    for _, email in ALL:
        blob = (email["html"] + email["text"]).lower()
        for phrase in ("business day", "within 24", "within 48", "hours", "tel:"):
            assert phrase not in blob, phrase


# ---------------------------------------------------------------- hosted assets


def test_email_assets_are_served_by_the_api_without_directory_listing():
    with TestClient(server.app) as c:
        r = c.get("/email-assets/logo-88.png")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert c.get("/email-assets/").status_code == 404
        assert c.get("/email-assets/missing.png").status_code == 404
        assert c.get("/email-assets/..%2Fserver.py").status_code == 404


def test_asset_base_points_at_the_api_by_default():
    from email_templates import components
    assert components.ASSET_BASE.startswith("https://") and components.ASSET_BASE.endswith("/email-assets/")


def test_empty_asset_env_values_fall_back_to_the_api_url():
    import subprocess
    env = dict(os.environ, EMAIL_ASSET_BASE_URL="", API_PUBLIC_URL="")
    out = subprocess.run([sys.executable, "-c", "from email_templates import components as c; print(c.ASSET_BASE)"],
                         cwd=Path(__file__).resolve().parent.parent, env=env, capture_output=True, text=True, check=True)
    assert out.stdout.strip().startswith("https://") and out.stdout.strip().endswith("/email-assets/")
