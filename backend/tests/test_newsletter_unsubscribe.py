"""Public newsletter unsubscribe: signed tokens, idempotency, no enumeration, Resend sync."""
import hashlib
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("ADMIN_API_KEY", "unit-test-admin-key")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("MONGO_URL", "")

import pytest
from fastapi.testclient import TestClient

import newsletter_tokens  # noqa: E402
import server  # noqa: E402

EMAIL = "parent@example.com"


@pytest.fixture()
def client():
    with TestClient(server.app) as c:
        server.db = server.MockDatabase()
        server.limiter.reset()
        yield c


@pytest.fixture()
def resend():
    with patch.object(server, "deliver_newsletter_welcome", new=AsyncMock(return_value=("sent", "em_test"))) as welcome, \
         patch.object(server.resend_audience, "subscribe_contact", new=AsyncMock(return_value="synced")) as sub, \
         patch.object(server.resend_audience, "unsubscribe_contact", new=AsyncMock(return_value="synced")) as unsub:
        yield {"welcome": welcome, "subscribe": sub, "unsubscribe": unsub}


def _row():
    return server.db.newsletter._documents[0]


def _subscribe(client, resend, email=EMAIL):
    assert client.post("/api/newsletter", json={"email": email}).status_code == 201
    return resend["welcome"].call_args.args[1]  # the token placed in the welcome email


def _unsubscribe(client, token):
    return client.post("/api/newsletter/unsubscribe", json={"token": token}).json()


# ----- tokens -----


def test_welcome_email_gets_a_signed_token_that_reveals_no_email(client, resend):
    token = _subscribe(client, resend)
    assert token.startswith("v1.") and EMAIL not in token
    assert newsletter_tokens.verify_token(token) == _row()["id"]
    assert "unsubscribe_token_hash" not in _row()  # nothing secret needs storing for signed tokens


def test_tampered_tokens_are_rejected():
    token = newsletter_tokens.make_token("11111111-2222-3333-4444-555555555555")
    prefix, subscriber_id, signature = token.split(".")
    flipped = signature[:-1] + ("A" if signature[-1] != "A" else "B")
    assert newsletter_tokens.verify_token(f"{prefix}.{subscriber_id}.{flipped}") is None
    assert newsletter_tokens.verify_token(f"{prefix}.99999999-2222-3333-4444-555555555555.{signature}") is None
    assert newsletter_tokens.verify_token("v1.not-enough-parts") is None


def test_tokens_are_bound_to_the_server_key(monkeypatch):
    token = newsletter_tokens.make_token("abc-123")
    monkeypatch.setenv("NEWSLETTER_UNSUBSCRIBE_SECRET", "a-different-key")
    assert newsletter_tokens.verify_token(token) is None


# ----- unsubscribe flow -----


def test_successful_unsubscribe_updates_mongodb_then_resend(client, resend):
    token = _subscribe(client, resend)
    body = _unsubscribe(client, token)
    assert body["success"] is True and body["status"] == "unsubscribed"
    row = _row()
    assert row["status"] == "unsubscribed" and row["unsubscribe_source"] == "link" and "unsubscribed_at" in row
    assert row["resend_sync_status"] == "synced"
    resend["unsubscribe"].assert_awaited_once_with(EMAIL)


def test_repeat_unsubscribe_is_a_friendly_success(client, resend):
    token = _subscribe(client, resend)
    _unsubscribe(client, token)
    again = _unsubscribe(client, token)
    assert again["success"] is True and again["status"] == "already_unsubscribed"
    assert resend["unsubscribe"].await_count == 1  # Resend already up to date: no extra call


def test_status_check_is_read_only(client, resend):
    token = _subscribe(client, resend)
    assert client.get("/api/newsletter/unsubscribe", params={"token": token}).json() == {"status": "subscribed"}
    assert _row()["status"] == "subscribed"
    _unsubscribe(client, token)
    assert client.get("/api/newsletter/unsubscribe", params={"token": token}).json() == {"status": "unsubscribed"}


@pytest.mark.parametrize("token", [
    "x" * 43,                                   # random garbage (legacy format, unknown)
    "v1.11111111-2222-3333-4444-555555555555.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",  # forged signature
    "parent@example.com-padding-padding",       # an email address is not a token
])
def test_invalid_or_tampered_tokens_change_nothing_and_reveal_nothing(client, resend, token):
    _subscribe(client, resend)
    body = _unsubscribe(client, token)
    assert body["success"] is False and body["status"] == "invalid"
    assert EMAIL not in str(body)
    assert client.get("/api/newsletter/unsubscribe", params={"token": token}).json() == {"status": "invalid"}
    assert _row()["status"] == "subscribed"
    resend["unsubscribe"].assert_not_awaited()


def test_resend_failure_keeps_the_unsubscribe_and_retries(client, resend):
    token = _subscribe(client, resend)
    resend["unsubscribe"].return_value = "failed"
    assert _unsubscribe(client, token)["status"] == "unsubscribed"
    assert _row()["status"] == "unsubscribed" and _row()["resend_sync_status"] == "pending"
    # A repeat click (or the background sync) retries Resend.
    resend["unsubscribe"].return_value = "synced"
    assert _unsubscribe(client, token)["status"] == "already_unsubscribed"
    assert _row()["resend_sync_status"] == "synced"


def test_one_click_unsubscribe_for_mail_apps(client, resend):
    token = _subscribe(client, resend)
    r = client.post("/api/newsletter/unsubscribe/one-click", params={"token": token}, data={"List-Unsubscribe": "One-Click"})
    assert r.status_code == 200 and r.json()["status"] == "unsubscribed"
    assert _row()["unsubscribe_source"] == "one_click"
    bad = client.post("/api/newsletter/unsubscribe/one-click", params={"token": "v1.x.y" + "z" * 20})
    assert bad.status_code == 400


def test_legacy_random_tokens_still_work(client, resend):
    _subscribe(client, resend)
    legacy = "legacy-random-token-issued-before-signing"
    _row()["unsubscribe_token_hash"] = hashlib.sha256(legacy.encode()).hexdigest()
    assert _unsubscribe(client, legacy)["status"] == "unsubscribed"


def test_unsubscribe_is_rate_limited(client, resend):
    codes = [client.post("/api/newsletter/unsubscribe", json={"token": "y" * 43}).status_code for _ in range(12)]
    assert 429 in codes


# ----- resubscription and sync -----


def test_deliberate_resubscription_reactivates_and_old_links_still_work(client, resend):
    first = _subscribe(client, resend)
    _unsubscribe(client, first)
    second = _subscribe(client, resend)
    row = _row()
    assert len(server.db.newsletter._documents) == 1
    assert row["status"] == "subscribed" and "resubscribed_at" in row
    assert resend["subscribe"].await_args.kwargs.get("reactivate", True) is True
    assert resend["welcome"].await_count == 2
    # Signed links are stable: an unsubscribe link from either email works.
    assert second == first
    assert _unsubscribe(client, first)["status"] == "unsubscribed"


def test_sync_never_resurrects_an_unsubscribed_record(client, resend):
    token = _subscribe(client, resend)
    _unsubscribe(client, token)
    resend["subscribe"].reset_mock()
    with patch.object(server.resend_audience, "has_api_key", return_value=True), \
         patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value="seg")), \
         patch.object(server, "RESEND_SYNC_PAUSE_SECONDS", 0):
        client.post("/api/admin/newsletter/sync", headers={"X-Admin-Key": os.environ["ADMIN_API_KEY"]})
    resend["subscribe"].assert_not_awaited()
    assert _row()["status"] == "unsubscribed"


def test_sync_respects_an_opt_out_made_in_resend_unless_the_person_resubscribed(client, resend):
    _subscribe(client, resend)
    _row()["resend_sync_status"] = "pending"  # e.g. the first sync failed
    resend["subscribe"].return_value = "unsubscribed_in_resend"
    with patch.object(server.resend_audience, "has_api_key", return_value=True), \
         patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value="seg")), \
         patch.object(server, "RESEND_SYNC_PAUSE_SECONDS", 0):
        summary = client.post("/api/admin/newsletter/sync", headers={"X-Admin-Key": os.environ["ADMIN_API_KEY"]}).json()["resend"]
    assert resend["subscribe"].await_args.kwargs["reactivate"] is False
    assert summary["unsubscribes_imported_from_resend"] == 1
    assert _row()["status"] == "unsubscribed" and _row()["unsubscribe_source"] == "resend"


def test_sync_reactivates_a_pending_deliberate_resubscription(client, resend):
    token = _subscribe(client, resend)
    _unsubscribe(client, token)
    resend["subscribe"].return_value = "failed"  # the immediate sync after re-signing fails
    _subscribe(client, resend)
    assert _row()["reactivation_pending"] is True
    resend["subscribe"].return_value = "synced"
    with patch.object(server.resend_audience, "has_api_key", return_value=True), \
         patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value="seg")), \
         patch.object(server, "RESEND_SYNC_PAUSE_SECONDS", 0):
        client.post("/api/admin/newsletter/sync", headers={"X-Admin-Key": os.environ["ADMIN_API_KEY"]})
    assert resend["subscribe"].await_args.kwargs["reactivate"] is True
    assert _row()["status"] == "subscribed" and _row()["reactivation_pending"] is False
