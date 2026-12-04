"""Newsletter mailing list: MongoDB (authoritative) kept in sync with a Resend segment.

All Resend calls are mocked; no network access, no real emails.
"""
import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("ADMIN_API_KEY", "unit-test-admin-key")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("MONGO_URL", "")

import resend_audience  # noqa: E402
import server  # noqa: E402

ADMIN = {"X-Admin-Key": os.environ["ADMIN_API_KEY"]}
SEGMENT = "seg_123"


@pytest.fixture()
def client():
    with TestClient(server.app) as c:
        yield c


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    server.db.newsletter = server.MockDatabase().newsletter
    server.limiter.reset()
    monkeypatch.setattr(server, "RESEND_SYNC_PAUSE_SECONDS", 0)
    resend_audience._reset_cache()
    yield


@pytest.fixture()
def resend():
    """Mock the Resend integration as seen by the routes."""
    with patch.object(server.resend_audience, "subscribe_contact", new=AsyncMock(return_value="synced")) as sub, \
         patch.object(server.resend_audience, "unsubscribe_contact", new=AsyncMock(return_value="synced")) as unsub, \
         patch.object(server.resend_audience, "contact_state", new=AsyncMock(return_value="subscribed")) as check, \
         patch.object(server.resend_audience, "has_api_key", return_value=True), \
         patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value=SEGMENT)), \
         patch.object(server, "deliver_newsletter_welcome", new=AsyncMock(return_value=("sent", "em_test"))) as welcome:
        yield {"subscribe": sub, "unsubscribe": unsub, "check": check, "welcome": welcome}


def _rows():
    return server.db.newsletter._documents


# ----------------------------------------------------------------- routes


def test_new_subscriber_is_saved_then_synced(client, resend):
    r = client.post("/api/newsletter", json={"email": "Parent@Example.com "})
    assert r.status_code == 201 and r.json()["message"] == "Thanks for subscribing!"
    assert len(_rows()) == 1 and _rows()[0]["email"] == "parent@example.com"
    resend["subscribe"].assert_awaited_once_with("parent@example.com", reactivate=True)
    resend["welcome"].assert_awaited_once()
    assert _rows()[0]["resend_sync_status"] == "synced"


def test_duplicate_subscriber_creates_no_record_and_no_second_welcome(client, resend):
    first = client.post("/api/newsletter", json={"email": "parent@example.com"})
    r = client.post("/api/newsletter", json={"email": "PARENT@example.com"})
    # Same public response as a new sign-up: the API never reveals who is subscribed.
    assert r.status_code == first.status_code == 201 and r.json() == first.json()
    assert len(_rows()) == 1
    assert resend["welcome"].await_count == 1
    # The repeat sign-up re-syncs the same contact (idempotent), it never creates a second one.
    assert resend["subscribe"].await_count == 2


def test_resend_failure_keeps_the_mongodb_subscription(client, resend):
    resend["subscribe"].return_value = "failed"
    r = client.post("/api/newsletter", json={"email": "parent@example.com"})
    assert r.status_code == 201 and r.json()["message"] == "Thanks for subscribing!"
    assert len(_rows()) == 1
    assert _rows()[0]["resend_sync_status"] == "pending"
    assert _rows()[0]["resend_last_result"] == "failed"


def test_resend_exception_inside_integration_never_breaks_signup(client):
    async def boom(*_a, **_k):
        raise httpx.ConnectError("down")

    with patch.object(resend_audience, "_request", new=boom), \
         patch.dict(os.environ, {"RESEND_API_KEY": "test-key", "RESEND_NEWSLETTER_SEGMENT_ID": SEGMENT}), \
         patch.object(server, "deliver_newsletter_welcome", new=AsyncMock(return_value=("sent", "em_test"))):
        r = client.post("/api/newsletter", json={"email": "parent@example.com"})
    assert r.status_code == 201
    assert _rows()[0]["resend_sync_status"] == "pending"


def test_admin_unsubscribe_marks_mongodb_and_resend(client, resend):
    client.post("/api/newsletter", json={"email": "parent@example.com"})
    r = client.post("/api/admin/newsletter/unsubscribe", json={"email": "parent@example.com"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "unsubscribed"
    resend["unsubscribe"].assert_awaited_once_with("parent@example.com")
    row = _rows()[0]
    assert row["status"] == "unsubscribed" and row["unsubscribe_source"] == "admin" and "unsubscribed_at" in row
    assert len(_rows()) == 1  # history kept, nothing deleted


def test_resubscribe_reactivates_the_same_record_and_resend_contact(client, resend):
    client.post("/api/newsletter", json={"email": "parent@example.com"})
    client.post("/api/admin/newsletter/unsubscribe", json={"email": "parent@example.com"}, headers=ADMIN)
    r = client.post("/api/newsletter", json={"email": "parent@example.com"})
    assert r.status_code == 201 and r.json()["message"] == "Thanks for subscribing!"
    assert len(_rows()) == 1
    row = _rows()[0]
    assert row["status"] == "subscribed" and "resubscribed_at" in row
    assert resend["subscribe"].await_count == 2  # initial + resubscribe
    assert resend["welcome"].await_count == 2


def test_signup_reply_is_identical_for_new_active_and_returning_subscribers(client, resend):
    """No enumeration: the public reply never reveals whether an address was already on the list."""
    new = client.post("/api/newsletter", json={"email": "parent@example.com"})
    active = client.post("/api/newsletter", json={"email": " Parent@Example.com"})
    client.post("/api/admin/newsletter/unsubscribe", json={"email": "parent@example.com"}, headers=ADMIN)
    returning = client.post("/api/newsletter", json={"email": "parent@example.com"})
    assert new.status_code == active.status_code == returning.status_code == 201
    assert new.json() == active.json() == returning.json() == {"success": True, "message": "Thanks for subscribing!"}
    assert len(_rows()) == 1 and _rows()[0]["status"] == "subscribed"  # one record, reactivated
    assert resend["welcome"].await_count == 2  # new + returning; never for the already-active repeat
    welcomed = [c.args[0] for c in resend["welcome"].await_args_list]
    assert welcomed == ["parent@example.com", "parent@example.com"]  # canonical address


def test_sync_migrates_existing_subscribers_and_respects_unsubscribes(client, resend):
    rows = _rows()
    rows += [
        {"id": "1", "email": "legacy-pending@example.com", "status": "pending"},          # existing, never synced
        {"id": "2", "email": "legacy-subscribed@example.com", "status": "subscribed"},    # existing, never synced
        {"id": "3", "email": "left@example.com", "status": "unsubscribed"},               # never synced
        {"id": "4", "email": "done@example.com", "status": "unsubscribed", "resend_sync_status": "synced"},
        {"id": "5", "email": "via-link@example.com", "status": "subscribed", "resend_sync_status": "synced"},
    ]
    resend["check"].side_effect = lambda email: "unsubscribed" if email == "via-link@example.com" else "subscribed"

    r = client.post("/api/admin/newsletter/sync", headers=ADMIN)
    assert r.status_code == 200
    summary = r.json()["resend"]
    assert summary["segment_found"] is True
    assert summary["added_or_updated"] == 2
    assert summary["unsubscribed_in_resend"] == 1
    assert summary["unsubscribes_imported_from_resend"] == 1
    synced = {c.args[0] for c in resend["subscribe"].await_args_list}
    assert synced == {"legacy-pending@example.com", "legacy-subscribed@example.com"}
    resend["unsubscribe"].assert_awaited_once_with("left@example.com")
    by_email = {row["email"]: row for row in rows}
    assert by_email["via-link@example.com"]["status"] == "unsubscribed"
    assert by_email["via-link@example.com"]["unsubscribe_source"] == "resend"
    assert len(rows) == 5  # never deletes

    # Running it again changes nothing.
    resend["subscribe"].reset_mock()
    resend["unsubscribe"].reset_mock()
    again = client.post("/api/admin/newsletter/sync", headers=ADMIN).json()["resend"]
    assert again["added_or_updated"] == 0 and again["unsubscribed_in_resend"] == 0
    resend["subscribe"].assert_not_awaited()


def test_sync_reports_when_resend_is_not_configured(client):
    with patch.object(server.resend_audience, "has_api_key", return_value=False):
        r = client.post("/api/admin/newsletter/sync", headers=ADMIN)
    assert r.status_code == 200 and r.json()["resend"]["configured"] is False


@pytest.mark.parametrize("headers", [{}, {"X-Admin-Key": "wrong"}])
def test_admin_sync_and_list_reject_unauthorized(client, resend, headers):
    assert client.post("/api/admin/newsletter/sync", headers=headers).status_code == 401
    assert client.get("/api/newsletter", headers=headers).status_code == 401
    assert client.post("/api/admin/newsletter/unsubscribe", json={"email": "x@example.com"}, headers=headers).status_code == 401
    resend["subscribe"].assert_not_awaited()
    resend["unsubscribe"].assert_not_awaited()


# ----------------------------------------------------------------- resend_audience module


class FakeResend:
    """Records requests and answers from a script of (method, path) -> (status, json)."""

    def __init__(self, script):
        self.script = script
        self.calls = []

    async def __call__(self, method, path, json=None):
        self.calls.append((method, path, json))
        status, body = self.script.get((method, path), (500, {}))
        return httpx.Response(status, json=body)


@pytest.fixture()
def configured(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("RESEND_NEWSLETTER_SEGMENT_ID", SEGMENT)


def _run(coro):
    return asyncio.run(coro)


def test_module_creates_contact_in_segment_when_new(configured):
    fake = FakeResend({
        ("PATCH", "/contacts/new%40example.com"): (404, {"name": "not_found"}),
        ("POST", "/contacts"): (201, {"object": "contact", "id": "c1"}),
    })
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.subscribe_contact("new@example.com")) == "synced"
    assert fake.calls[1] == ("POST", "/contacts", {"email": "new@example.com", "unsubscribed": False, "segments": [{"id": SEGMENT}]})


def test_module_reenables_existing_contact_without_creating_a_duplicate(configured):
    fake = FakeResend({
        ("PATCH", "/contacts/old%40example.com"): (200, {"object": "contact", "id": "c1"}),
        ("POST", f"/contacts/old%40example.com/segments/{SEGMENT}"): (201, {}),
    })
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.subscribe_contact("old@example.com")) == "synced"
    assert ("PATCH", "/contacts/old%40example.com", {"unsubscribed": False}) in fake.calls
    assert not any(c[:2] == ("POST", "/contacts") for c in fake.calls)


def test_module_accepts_contact_already_in_segment(configured):
    fake = FakeResend({
        ("PATCH", "/contacts/old%40example.com"): (200, {}),
        ("POST", f"/contacts/old%40example.com/segments/{SEGMENT}"): (422, {"name": "validation_error"}),
        ("GET", "/contacts/old%40example.com/segments"): (200, {"data": [{"id": SEGMENT}]}),
    })
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.subscribe_contact("old@example.com")) == "synced"


def test_module_failure_and_missing_key_never_raise(configured, monkeypatch):
    fake = FakeResend({("PATCH", "/contacts/a%40example.com"): (500, {})})
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.subscribe_contact("a@example.com")) == "failed"
        assert _run(resend_audience.unsubscribe_contact("a@example.com")) == "failed"
    monkeypatch.delenv("RESEND_API_KEY")
    fake = FakeResend({})
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.subscribe_contact("a@example.com")) == "not_configured"
    assert fake.calls == []


def test_module_unsubscribe_marks_contact_and_tolerates_missing(configured):
    fake = FakeResend({("PATCH", "/contacts/a%40example.com"): (404, {})})
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.unsubscribe_contact("a@example.com")) == "synced"
    assert fake.calls == [("PATCH", "/contacts/a%40example.com", {"unsubscribed": True})]


def test_module_finds_segment_by_name_and_only_creates_when_allowed(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.delenv("RESEND_NEWSLETTER_SEGMENT_ID", raising=False)
    fake = FakeResend({("GET", "/segments"): (200, {"data": [{"id": "seg_other", "name": "Other"}]}),
                       ("POST", "/segments"): (201, {"id": "seg_new"})})
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.get_segment_id()) is None
        assert not any(c[:2] == ("POST", "/segments") for c in fake.calls)
        assert _run(resend_audience.get_segment_id(create_if_missing=True)) == "seg_new"
    assert ("POST", "/segments", {"name": "Tiny Explorers Newsletter"}) in fake.calls

    resend_audience._reset_cache()
    fake = FakeResend({("GET", "/segments"): (200, {"data": [{"id": "seg_te", "name": "Tiny Explorers Newsletter"}]})})
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.get_segment_id(create_if_missing=True)) == "seg_te"
    assert not any(c[:2] == ("POST", "/segments") for c in fake.calls)


def test_module_reads_unsubscribed_flag(configured):
    fake = FakeResend({("GET", "/contacts/a%40example.com"): (200, {"unsubscribed": True}),
                       ("GET", "/contacts/b%40example.com"): (404, {})})
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.is_unsubscribed_in_resend("a@example.com")) is True
        assert _run(resend_audience.is_unsubscribed_in_resend("b@example.com")) is None


def test_sync_works_in_batches_and_reports_more_to_do(client, resend, monkeypatch):
    monkeypatch.setattr(server, "RESEND_SYNC_BATCH", 2)
    _rows().extend({"id": str(i), "email": f"p{i}@example.com", "status": "pending"} for i in range(3))
    first = client.post("/api/admin/newsletter/sync", headers=ADMIN).json()["resend"]
    assert first["added_or_updated"] == 2 and first["more_to_do"] is True
    second = client.post("/api/admin/newsletter/sync", headers=ADMIN).json()["resend"]
    assert second["added_or_updated"] == 1
    assert all(r["resend_sync_status"] == "synced" for r in _rows())


def test_sync_without_segment_changes_nothing(client, resend):
    _rows().append({"id": "1", "email": "p@example.com", "status": "pending"})
    with patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value=None)):
        summary = client.post("/api/admin/newsletter/sync", headers=ADMIN).json()["resend"]
    assert summary["segment_found"] is False
    resend["subscribe"].assert_not_awaited()


def test_admin_diagnostics_requires_key_and_reveals_no_secrets(client, monkeypatch):
    assert client.get("/api/admin/diagnostics").status_code == 401
    monkeypatch.setenv("RESEND_API_KEY", "re_test_secret_value")
    fake = FakeResend({("GET", "/segments"): (403, {"name": "restricted_api_key"})})
    with patch.object(resend_audience, "_request", new=fake):
        body = client.get("/api/admin/diagnostics", headers=ADMIN).json()
    assert body["resend"]["segments_endpoint_status"] == 403
    assert "re_test_secret_value" not in str(body)
    assert set(body) == {"database", "database_error", "resend", "newsletter_sync"}


def test_module_background_sync_leaves_resend_opt_outs_alone(configured):
    fake = FakeResend({("GET", "/contacts/out%40example.com"): (200, {"unsubscribed": True})})
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.subscribe_contact("out@example.com", reactivate=False)) == "unsubscribed_in_resend"
    assert not any(c[0] == "PATCH" for c in fake.calls)


def test_module_background_sync_creates_missing_contacts(configured):
    fake = FakeResend({
        ("GET", "/contacts/new%40example.com"): (404, {}),
        ("PATCH", "/contacts/new%40example.com"): (404, {}),
        ("POST", "/contacts"): (201, {"id": "c1"}),
    })
    with patch.object(resend_audience, "_request", new=fake):
        assert _run(resend_audience.subscribe_contact("new@example.com", reactivate=False)) == "synced"


def test_welcome_email_has_visible_unsubscribe_text_part_and_one_click_headers():
    import email_service
    content = email_service.newsletter_welcome_content("v1.abc-123.SIG")
    assert "Unsubscribe</a>" in content["html"] and "/unsubscribe?token=v1.abc-123.SIG" in content["html"]
    assert "Unsubscribe: " in content["text"] and "/unsubscribe?token=v1.abc-123.SIG" in content["text"]
    assert content["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "/api/newsletter/unsubscribe/one-click?token=v1.abc-123.SIG" in content["headers"]["List-Unsubscribe"]
    assert "mailto:hello@tinyexplorersbda.com" in content["headers"]["List-Unsubscribe"]
    # (The approved design uses an @media block for mobile; no scripts, ever.)
    for banned in ("tinyexplorers.bm", "441", "<script"):
        assert banned not in content["html"]
    assert "Where Learning Blossoms, and Adventures Begin." in content["html"]
