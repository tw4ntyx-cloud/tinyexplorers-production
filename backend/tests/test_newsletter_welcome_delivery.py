"""Newsletter welcome email: delivered once per subscription period, reliably.

The real deliver_newsletter_welcome / _attempt_welcome logic runs; only the HTTP
call to Resend (email_service._post_email) and the Resend Contacts calls are
faked. FakeResend honours Idempotency-Key the way Resend does: a repeated key
returns the original response and sends nothing new. No network, no real email.
"""
import asyncio
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("ADMIN_API_KEY", "unit-test-admin-key")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("MONGO_URL", "")

import email_service  # noqa: E402
import server  # noqa: E402

ADMIN = {"X-Admin-Key": os.environ["ADMIN_API_KEY"]}
EMAIL = "parent@example.com"
REPLY = {"success": True, "message": "Thanks for subscribing!"}


class FakeResend:
    """POST /emails with Resend's idempotency semantics and scriptable failures.

    Each queued behaviour is used for one request; afterwards requests succeed.
      "ok"             accepted
      "slow"           accepted after `slow_seconds`
      "hang"           never answers in time (the client times out; nothing accepted)
      "accept_timeout" Resend accepts and sends, but the response is lost (client times out)
      "tls"            connection fails before reaching Resend
      500 / 429 / 422  that HTTP error, nothing accepted
    """

    def __init__(self):
        self.behaviours = []
        self.slow_seconds = 0.3
        self.accepted = {}  # idempotency key -> email id
        self.delivered = []  # (to, key) of every email actually sent
        self.requests = []  # (to, key) of every request received
        self.in_flight = set()

    async def post(self, params, key):
        self.requests.append((params["to"], key))
        if key in self.in_flight:  # Resend: 409 concurrent_idempotent_requests
            return httpx.Response(409, json={"name": "concurrent_idempotent_requests"})
        self.in_flight.add(key)
        try:
            return await self._post(params, key)
        finally:
            self.in_flight.discard(key)

    async def _post(self, params, key):
        behaviour = self.behaviours.pop(0) if self.behaviours else "ok"
        if behaviour == "tls":
            raise httpx.ConnectError("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol")
        if behaviour == "hang":
            await asyncio.sleep(10)
        if isinstance(behaviour, int):
            return httpx.Response(behaviour, json={"name": "error", "message": "x"})
        if behaviour == "slow":
            await asyncio.sleep(self.slow_seconds)
        if key in self.accepted:  # idempotent replay: same response, no second email
            return httpx.Response(200, json={"id": self.accepted[key]})
        self.accepted[key] = f"em_{len(self.accepted) + 1}"
        self.delivered.append((params["to"], key))
        if behaviour == "accept_timeout":
            await asyncio.sleep(10)
        return httpx.Response(200, json={"id": self.accepted[key]})

    def delivered_to(self, email=EMAIL):
        return [k for to, k in self.delivered if to == email]


@pytest.fixture()
def fake(monkeypatch):
    server.db = server.MockDatabase()
    server.limiter.reset()
    f = FakeResend()
    monkeypatch.setattr(email_service, "RESEND_API_KEY", "dummy-key-for-test")
    monkeypatch.setattr(email_service, "_post_email", f.post)
    monkeypatch.setattr(email_service, "WELCOME_SEND_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(server, "RESEND_SYNC_PAUSE_SECONDS", 0)
    with patch.object(server.resend_audience, "subscribe_contact", new=AsyncMock(return_value="synced")) as sub, \
         patch.object(server.resend_audience, "unsubscribe_contact", new=AsyncMock(return_value="synced")), \
         patch.object(server.resend_audience, "contact_state", new=AsyncMock(return_value="subscribed")) as state, \
         patch.object(server.resend_audience, "has_api_key", return_value=True), \
         patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value="seg")):
        f.subscribe_contact = sub
        f.contact_state = state
        yield f


@pytest.fixture()
def client(fake):
    with TestClient(server.app) as c:
        yield c


def _row(email=EMAIL):
    return next(d for d in server.db.newsletter._documents if d["email"] == email)


def _signup(client, email=EMAIL):
    r = client.post("/api/newsletter", json={"email": email})
    assert r.status_code == 201 and r.json() == REPLY
    return r


def _unsubscribe(client, email=EMAIL):
    token = server.newsletter_tokens.make_token(_row(email)["id"])
    assert client.post("/api/newsletter/unsubscribe", json={"token": token}).json()["status"] == "unsubscribed"


def _retry(monkeypatch):
    monkeypatch.setattr(server, "WELCOME_RETRY_MIN_GAP_SECONDS", 0)
    return asyncio.run(server.retry_pending_welcomes())


# 1 -------------------------------------------------------------- new subscriber


def test_new_subscriber_gets_exactly_one_welcome_inside_the_request(client, fake):
    _signup(client)
    assert len(fake.delivered_to()) == 1
    row = _row()
    assert row["welcome_status"] == "sent" and row["welcome_email_id"] == "em_1" and row["welcome_attempts"] == 1
    assert row["welcome_idempotency_key"] == f"newsletter-welcome/{row['id']}/{row['created_at']}"
    assert fake.requests[0][1] == row["welcome_idempotency_key"]  # sent as the Idempotency-Key header
    fake.subscribe_contact.assert_awaited_once_with(EMAIL, reactivate=True)
    assert len(server.db.newsletter._documents) == 1


# 2 -------------------------------------------------------------- active duplicate


def test_active_duplicate_gets_no_second_welcome_and_no_second_record(client, fake):
    _signup(client)
    _row()["welcome_last_attempt_at"] = "2026-01-01T00:00:00+00:00"  # long after: no gap to hide behind
    _signup(client, " PARENT@example.com ")
    _signup(client)
    assert len(fake.delivered_to()) == 1 and len(fake.requests) == 1
    assert len(server.db.newsletter._documents) == 1
    assert fake.subscribe_contact.await_count == 3  # each deliberate sign-up re-syncs the contact


def test_legacy_active_record_without_welcome_tracking_is_not_sent_a_welcome(client, fake):
    """Records from before welcome tracking: unknown whether a welcome went out, so never resend."""
    server.db.newsletter._documents.append({"id": "legacy-1", "email": EMAIL, "status": "subscribed",
                                            "created_at": "2026-11-01T00:00:00+00:00", "resend_sync_status": "synced"})
    _signup(client)
    assert fake.requests == []
    assert "welcome_status" not in _row()


# 3 -------------------------------------------------------------- unsubscribe -> resubscribe


def test_deliberate_resubscribe_after_unsubscribe_gets_a_new_welcome(client, fake):
    _signup(client)
    _unsubscribe(client)
    _signup(client)
    keys = fake.delivered_to()
    assert len(keys) == 2 and keys[0] != keys[1]  # a new subscription period, a new key
    row = _row()
    assert row["status"] == "subscribed" and row["welcome_status"] == "sent"
    assert row["welcome_idempotency_key"].endswith(row["resubscribed_at"])
    assert fake.subscribe_contact.await_args.kwargs["reactivate"] is True
    _signup(client)  # and a repeat of the re-sign-up does not send a third
    assert len(fake.delivered_to()) == 2


# 4 -------------------------------------------------------------- contact missing in Resend


def test_resend_deleted_contact_is_recreated_on_signup_without_a_duplicate_welcome(client, fake):
    _signup(client)
    # The contact is deleted in the Resend dashboard; MongoDB still says subscribed.
    _signup(client)
    fake.subscribe_contact.assert_awaited_with(EMAIL, reactivate=True)  # PATCH 404 -> POST /contacts
    assert len(fake.delivered_to()) == 1
    assert _row()["status"] == "subscribed"


def test_sync_recreates_a_contact_missing_from_resend_and_sends_nothing(client, fake):
    _signup(client)
    fake.contact_state.return_value = "missing"
    fake.subscribe_contact.reset_mock()
    summary = client.post("/api/admin/newsletter/sync", headers=ADMIN).json()["resend"]
    assert summary["recreated_missing_contacts"] == 1
    fake.subscribe_contact.assert_awaited_once_with(EMAIL, create_segment_if_missing=True, reactivate=False)
    assert _row()["status"] == "subscribed"  # a deletion is not an unsubscribe
    assert len(fake.delivered_to()) == 1  # no welcome from the sync


def test_sync_never_reenables_a_missing_contact_that_reappears_opted_out(client, fake):
    _signup(client)
    fake.contact_state.return_value = "missing"
    fake.subscribe_contact.return_value = "unsubscribed_in_resend"
    summary = client.post("/api/admin/newsletter/sync", headers=ADMIN).json()["resend"]
    assert summary["unsubscribes_imported_from_resend"] == 1
    assert _row()["status"] == "unsubscribed"


# 5 / 6 / 7 ------------------------------------------------- slow, timeout, hard failure


def test_slow_resend_within_the_timeout_still_delivers_in_the_request(client, fake):
    fake.behaviours = ["slow"]
    _signup(client)
    assert len(fake.delivered_to()) == 1 and _row()["welcome_status"] == "sent"


@pytest.mark.parametrize("behaviour", ["hang", "tls", 500, 429])
def test_unconfirmed_send_keeps_the_subscription_and_leaves_the_welcome_pending(client, fake, behaviour):
    fake.behaviours = [behaviour]
    _signup(client)  # still the normal reply: the subscription itself succeeded
    row = _row()
    assert row["status"] == "subscribed"
    assert row["welcome_status"] == "pending" and row["welcome_attempts"] == 1
    assert row["welcome_last_result"].startswith("retry")


def test_request_is_bounded_when_resend_hangs(client, fake, monkeypatch):
    monkeypatch.setattr(email_service, "WELCOME_SEND_TIMEOUT_SECONDS", 0.2)
    fake.behaviours = ["hang"]
    t0 = time.perf_counter()
    _signup(client)
    assert time.perf_counter() - t0 < 3
    assert _row()["welcome_last_result"] == "retry:TimeoutError"


def test_hard_failure_is_recorded_and_not_retried(client, fake, monkeypatch):
    fake.behaviours = [422]
    _signup(client)
    assert _row()["welcome_status"] == "failed" and _row()["welcome_last_result"] == "failed:http_422"
    assert _retry(monkeypatch)["pending"] == 0
    assert len(fake.requests) == 1


# 8 / 9 ------------------------------------------------------------- retries, no duplicates


def test_retry_delivers_a_failed_attempt_with_the_same_key(client, fake, monkeypatch):
    fake.behaviours = [500]
    _signup(client)
    assert fake.delivered == []
    assert _retry(monkeypatch) == {"pending": 1, "sent": 1, "retry": 0, "failed": 0}
    assert fake.requests[0][1] == fake.requests[1][1]
    assert _row()["welcome_status"] == "sent" and _row()["welcome_attempts"] == 2
    assert _retry(monkeypatch)["pending"] == 0  # nothing left to do
    assert len(fake.delivered_to()) == 1


def test_timeout_after_resend_accepted_never_produces_a_duplicate(client, fake, monkeypatch):
    monkeypatch.setattr(email_service, "WELCOME_SEND_TIMEOUT_SECONDS", 0.2)
    fake.behaviours = ["accept_timeout"]
    _signup(client)
    assert len(fake.delivered_to()) == 1  # Resend sent it...
    assert _row()["welcome_status"] == "pending"  # ...but the app could not confirm it
    _retry(monkeypatch)  # background retry, same Idempotency-Key
    _signup(client)  # and the person, not having noticed the email, signs up again
    _retry(monkeypatch)
    assert len(fake.delivered_to()) == 1  # still exactly one email
    assert _row()["welcome_status"] == "sent" and _row()["welcome_email_id"] == "em_1"


def test_repeat_signup_completes_a_pending_welcome_with_the_same_key(client, fake, monkeypatch):
    fake.behaviours = ["tls"]
    _signup(client)
    monkeypatch.setattr(server, "WELCOME_RETRY_MIN_GAP_SECONDS", 0)
    _signup(client)
    assert len(fake.delivered_to()) == 1 and _row()["welcome_status"] == "sent"
    assert fake.requests[0][1] == fake.requests[1][1]


def test_retry_waits_between_attempts(client, fake):
    fake.behaviours = [500]
    _signup(client)
    assert asyncio.run(server.retry_pending_welcomes())["sent"] == 0  # default 60 s gap not yet passed
    assert len(fake.requests) == 1


def test_concurrent_attempts_send_once(client, fake, monkeypatch):
    fake.behaviours = [500, "slow", "slow"]
    _signup(client)

    async def both():
        return await asyncio.gather(server._attempt_welcome(EMAIL), server._attempt_welcome(EMAIL))

    monkeypatch.setattr(server, "WELCOME_RETRY_MIN_GAP_SECONDS", 0)
    outcomes = asyncio.run(both())
    # Even with no gap, the second attempt cannot duplicate it: same key, Resend refuses the overlap.
    assert sorted(outcomes) == ["retry", "sent"]
    assert len(fake.delivered_to()) == 1 and _row()["welcome_status"] == "sent"


def test_overlapping_attempt_is_skipped_within_the_gap(client, fake, monkeypatch):
    fake.behaviours = [500, "slow"]
    _signup(client)
    _row()["welcome_last_attempt_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()

    async def both():
        return await asyncio.gather(server._attempt_welcome(EMAIL), server._attempt_welcome(EMAIL))

    assert sorted(asyncio.run(both()), key=str) == sorted(["sent", None], key=str)
    assert len(fake.requests) == 2  # the failed first attempt + one retry


def test_retries_stop_inside_resends_idempotency_window(client, fake, monkeypatch):
    fake.behaviours = ["accept_timeout"]
    monkeypatch.setattr(email_service, "WELCOME_SEND_TIMEOUT_SECONDS", 0.2)
    _signup(client)
    _row()["welcome_first_attempt_at"] = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    assert _retry(monkeypatch)["failed"] == 1
    assert _row()["welcome_status"] == "failed" and _row()["welcome_last_result"] == "expired"
    assert len(fake.requests) == 1  # never re-sent once Resend could no longer deduplicate it


def test_retries_give_up_after_the_maximum_attempts(client, fake, monkeypatch):
    monkeypatch.setattr(server, "WELCOME_MAX_ATTEMPTS", 3)
    fake.behaviours = [500, 500, 500, 500]
    _signup(client)
    _retry(monkeypatch)
    _retry(monkeypatch)
    assert _row()["welcome_status"] == "failed" and len(fake.requests) == 3
    _retry(monkeypatch)
    assert len(fake.requests) == 3


def test_already_used_key_is_treated_as_sent(client, fake, monkeypatch):
    fake.behaviours = ["tls"]
    _signup(client)

    async def conflict(params, key):
        return httpx.Response(409, json={"name": "invalid_idempotent_request"})

    monkeypatch.setattr(email_service, "_post_email", conflict)
    _retry(monkeypatch)
    assert _row()["welcome_status"] == "sent"


def test_concurrent_request_conflict_is_retried(client, fake, monkeypatch):
    fake.behaviours = [409]
    _signup(client)
    assert _row()["welcome_status"] == "pending"


def test_admin_sync_also_retries_pending_welcomes(client, fake, monkeypatch):
    fake.behaviours = [500]
    _signup(client)
    monkeypatch.setattr(server, "WELCOME_RETRY_MIN_GAP_SECONDS", 0)
    body = client.post("/api/admin/newsletter/sync", headers=ADMIN).json()
    assert body["welcome_retry"]["sent"] == 1 and len(fake.delivered_to()) == 1


def test_background_retry_loop_retries_pending_welcomes(client, fake, monkeypatch):
    fake.behaviours = [500]
    _signup(client)
    monkeypatch.setattr(server, "WELCOME_RETRY_MIN_GAP_SECONDS", 0)
    monkeypatch.setattr(server, "WELCOME_RETRY_START_DELAY_SECONDS", 0)
    monkeypatch.setattr(server, "WELCOME_RETRY_INTERVAL_SECONDS", 0.05)

    async def run_briefly():
        task = asyncio.create_task(server._welcome_retry_loop())
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(run_briefly())
    assert _row()["welcome_status"] == "sent" and len(fake.delivered_to()) == 1


# 10 ------------------------------------------------------------- opt-outs respected


def test_pending_welcome_is_never_sent_after_an_unsubscribe(client, fake, monkeypatch):
    fake.behaviours = [500]
    _signup(client)
    _unsubscribe(client)
    assert _retry(monkeypatch)["sent"] == 0
    assert fake.delivered == []


def test_pending_welcome_is_never_sent_after_an_opt_out_imported_from_resend(client, fake, monkeypatch):
    fake.behaviours = [500]
    _signup(client)
    fake.contact_state.return_value = "unsubscribed"  # unsubscribed via a Broadcast link
    monkeypatch.setattr(server, "WELCOME_RETRY_MIN_GAP_SECONDS", 3600)  # keep the admin sync's retry out of it
    client.post("/api/admin/newsletter/sync", headers=ADMIN)
    assert _row()["status"] == "unsubscribed"
    assert _retry(monkeypatch)["sent"] == 0
    assert fake.delivered == []


# 11 ------------------------------------------------------------- no enumeration


def test_reply_is_identical_whatever_happened_to_the_welcome(client, fake):
    replies = []
    fake.behaviours = ["ok"]
    replies.append(client.post("/api/newsletter", json={"email": "a@example.com"}))  # new, sent
    replies.append(client.post("/api/newsletter", json={"email": "a@example.com"}))  # active duplicate
    fake.behaviours = [500]
    replies.append(client.post("/api/newsletter", json={"email": "b@example.com"}))  # new, send failed
    fake.behaviours = [422]
    replies.append(client.post("/api/newsletter", json={"email": "c@example.com"}))  # new, rejected
    _unsubscribe(client, "a@example.com")
    replies.append(client.post("/api/newsletter", json={"email": "a@example.com"}))  # returning
    assert {r.status_code for r in replies} == {201}
    assert all(r.json() == REPLY for r in replies)


def test_logs_never_contain_the_full_address(client, fake, caplog):
    fake.behaviours = ["tls"]
    with caplog.at_level(logging.INFO):
        _signup(client)
    assert EMAIL not in caplog.text
