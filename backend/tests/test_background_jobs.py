"""Automatic newsletter sync, database reconnect and the public health payload."""
import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import OperationFailure, ServerSelectionTimeoutError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("ADMIN_API_KEY", "unit-test-admin-key")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("MONGO_URL", "")

import resend_audience  # noqa: E402
import server  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    server.db = server.MockDatabase()
    monkeypatch.setattr(server, "mongo_status", "connected")
    monkeypatch.setattr(server, "RESEND_SYNC_PAUSE_SECONDS", 0)
    server.newsletter_sync_state.update(status="not_started", last_run=None, last_summary=None)
    yield


def _run(coro):
    return asyncio.run(coro)


def test_auto_sync_migrates_until_done_and_reports_ok():
    server.db.newsletter._documents.extend(
        {"id": str(i), "email": f"p{i}@example.com", "status": "subscribed"} for i in range(5)
    )
    with patch.object(server, "RESEND_SYNC_BATCH", 2), \
         patch.object(server.resend_audience, "has_api_key", return_value=True), \
         patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value="seg")), \
         patch.object(server.resend_audience, "subscribe_contact", new=AsyncMock(return_value="synced")) as sub, \
         patch.object(server.resend_audience, "is_unsubscribed_in_resend", new=AsyncMock(return_value=False)):
        state = _run(server.run_newsletter_sync_until_done())
    assert state["status"] == "ok" and state["last_summary"]["added_or_updated"] == 5
    assert sub.await_count == 5
    assert all(r["resend_sync_status"] == "synced" for r in server.db.newsletter._documents)


def test_auto_sync_reports_access_denied_for_a_sending_only_key():
    with patch.object(server.resend_audience, "has_api_key", return_value=True), \
         patch.object(server.resend_audience, "get_segment_id", new=AsyncMock(return_value=None)), \
         patch.object(resend_audience, "last_segment_status", 401):
        state = _run(server.run_newsletter_sync_until_done())
    assert state["status"] == "resend_access_denied"


def test_auto_sync_waits_for_database_and_needs_a_key(monkeypatch):
    with patch.object(server.resend_audience, "has_api_key", return_value=False):
        assert _run(server.run_newsletter_sync_until_done())["status"] == "not_configured"
    monkeypatch.setattr(server, "mongo_status", "unavailable")
    with patch.object(server.resend_audience, "has_api_key", return_value=True):
        assert _run(server.run_newsletter_sync_until_done())["status"] == "waiting_for_database"


def test_lock_allows_one_runner_at_a_time():
    first = _run(server._acquire_lock("job", 60))
    assert first is not None
    assert _run(server._acquire_lock("job", 60)) is None
    _run(server._release_lock("job", first))
    assert _run(server._acquire_lock("job", 60)) is not None


def test_mongo_errors_are_classified_without_details():
    assert server._classify_mongo_error(OperationFailure("bad auth", code=8000)) == "auth"
    assert server._classify_mongo_error(ServerSelectionTimeoutError("x.mongodb.net timed out")) == "network"
    assert server._classify_mongo_error(ValueError("?")) == "other"


def test_reconnect_loop_retries_while_unavailable(monkeypatch):
    calls = []

    async def fake_startup():
        calls.append(1)
        server.mongo_status = "connected"

    async def scenario():
        task = asyncio.create_task(server._database_reconnect_loop())
        await asyncio.sleep(0.05)
        task.cancel()

    monkeypatch.setattr(server, "mongo_status", "unavailable")
    monkeypatch.setattr(server, "DB_RECONNECT_SECONDS", 0.01)
    monkeypatch.setattr(server, "startup_db", fake_startup)
    _run(scenario())
    assert len(calls) == 1  # stops retrying once connected


def test_public_health_shows_coarse_states_only(monkeypatch):
    with TestClient(server.app) as client:
        monkeypatch.setattr(server, "mongo_status", "unavailable")
        monkeypatch.setattr(server, "mongo_issue", "network")
        server.newsletter_sync_state.update(status="ok", last_run="2026-12-02T00:00:00+00:00", last_summary={"added_or_updated": 7})
        body = client.get("/api/health").json()
    assert body["database"] == "unavailable" and body["database_issue"] == "network"
    assert body["newsletter_sync"] == {"status": "ok", "last_run": "2026-12-02T00:00:00+00:00"}
    assert "7" not in str(body["newsletter_sync"]) and "last_summary" not in str(body)
