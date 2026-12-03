import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import hashlib
import secrets

from dotenv import load_dotenv
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator
from pymongo.errors import DuplicateKeyError, PyMongoError
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.middleware.cors import CORSMiddleware

import newsletter_tokens
import resend_audience
from email_service import (
    send_enrollment_admin_notification,
    send_enrollment_confirmation,
    send_generic_admin_notification,
    send_generic_confirmation,
    send_newsletter_welcome,
)

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

ENVIRONMENT = os.environ.get("ENVIRONMENT", "development").strip()
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
MONGO_URL = os.environ.get("MONGO_URL", "").strip()
DB_NAME = os.environ.get("DB_NAME", "tiny_explorers").strip()
ADMIN_API_KEY = os.environ.get("ADMIN_API_KEY", "").strip()
CORS_ORIGINS_RAW = os.environ.get("CORS_ORIGINS", "http://localhost:3000")
CORS_ALLOW_CREDENTIALS = os.environ.get("CORS_ALLOW_CREDENTIALS", "false").strip().lower() in (
    "1",
    "true",
    "yes",
)

# Number of trusted reverse proxies in front of the app that append the caller's
# address to X-Forwarded-For. 0 (default) ignores the header entirely, which is
# correct when clients connect directly. On Google Cloud Run set this to 1: its
# front end appends the real client IP as the last entry. Anything a client
# puts earlier in the header is ignored, so it cannot be used to dodge limits.
TRUSTED_PROXY_HOPS = max(0, int(os.environ.get("TRUSTED_PROXY_HOPS", "0") or 0))

CORS_ORIGINS = [origin.strip() for origin in CORS_ORIGINS_RAW.split(",") if origin.strip()]
if not CORS_ORIGINS:
    CORS_ORIGINS = ["http://localhost:3000"]

if CORS_ORIGINS == ["*"] and CORS_ALLOW_CREDENTIALS:
    logger.warning(
        "CORS_ALLOW_CREDENTIALS is enabled while allow_origins is set to wildcard '*'. "
        "Disabling credentials support for safety."
    )
    CORS_ALLOW_CREDENTIALS = False


def _matches(document: Dict[str, Any], query: Optional[Dict[str, Any]] = None) -> bool:
    if not query:
        return True
    for key, value in query.items():
        if isinstance(value, dict) and "$in" in value:
            if document.get(key) not in value["$in"]:
                return False
        elif document.get(key) != value:
            return False
    return True


class InMemoryCursor:
    def __init__(self, items: List[Dict[str, Any]], query: Optional[Dict[str, Any]] = None, projection: Optional[Dict[str, Any]] = None):
        self._items = items
        self._query = query or {}
        self._projection = projection or {}
        self._sort_key: Optional[str] = None
        self._sort_reverse = False

    def sort(self, key: str, direction: int = 1) -> "InMemoryCursor":
        self._sort_key = key
        self._sort_reverse = direction < 0
        return self

    async def to_list(self, length: int) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        for item in self._items:
            if _matches(item, self._query):
                row = dict(item)
                if self._projection.get("_id") == 0 and "_id" in row:
                    row.pop("_id", None)
                results.append(row)
                if len(results) >= length:
                    break

        if self._sort_key:
            results.sort(key=lambda row: row.get(self._sort_key), reverse=self._sort_reverse)

        return results


class InMemoryCollection:
    def __init__(self, unique_fields: tuple = ()) -> None:
        self._documents: List[Dict[str, Any]] = []
        # Mirrors the unique indexes created in MongoDB (see ensure_indexes).
        self._unique_fields = unique_fields

    async def find_one(self, query: Optional[Dict[str, Any]] = None, projection: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        query = query or {}
        for document in self._documents:
            if _matches(document, query):
                result = dict(document)
                if projection and projection.get("_id") == 0:
                    result.pop("_id", None)
                return result
        return None

    async def insert_one(self, document: Dict[str, Any]) -> Any:
        for field in self._unique_fields:
            if any(existing.get(field) == document.get(field) for existing in self._documents):
                raise DuplicateKeyError(f"duplicate key on {field}")
        doc = dict(document)
        _id = str(uuid.uuid4())
        doc["_id"] = _id
        self._documents.append(doc)

        class InsertOneResult:
            def __init__(self, inserted_id: str) -> None:
                self.inserted_id = inserted_id

        return InsertOneResult(inserted_id=_id)

    async def update_one(self, query: Dict[str, Any], update: Dict[str, Any]) -> Any:
        matched = 0
        for document in self._documents:
            if _matches(document, query):
                matched = 1
                document.update(update.get("$set", {}))
                break

        class UpdateResult:
            def __init__(self, matched_count: int) -> None:
                self.matched_count = matched_count
                self.modified_count = matched_count

        return UpdateResult(matched_count=matched)

    async def delete_many(self, query: Dict[str, Any]) -> Any:
        before = len(self._documents)
        self._documents = [doc for doc in self._documents if not _matches(doc, query)]

        class DeleteResult:
            def __init__(self, deleted_count: int) -> None:
                self.deleted_count = deleted_count

        return DeleteResult(deleted_count=before - len(self._documents))

    def find(self, query: Optional[Dict[str, Any]] = None, projection: Optional[Dict[str, Any]] = None) -> InMemoryCursor:
        return InMemoryCursor(list(self._documents), query=query, projection=projection)


class MockDatabase:
    def __init__(self) -> None:
        self.newsletter = InMemoryCollection(unique_fields=("email",))
        self.enrollment = InMemoryCollection()
        self.inquiry = InMemoryCollection()
        self.admissions = InMemoryCollection()
        self.app_locks = InMemoryCollection(unique_fields=("name",))


class DatabaseUnavailableError(RuntimeError):
    """Raised when MongoDB is required (production) but unreachable."""


class _UnavailableCollection:
    """Every operation fails loudly instead of silently "succeeding" in memory."""

    async def find_one(self, *args: Any, **kwargs: Any) -> Any:
        raise DatabaseUnavailableError("MongoDB is not available")

    async def insert_one(self, *args: Any, **kwargs: Any) -> Any:
        raise DatabaseUnavailableError("MongoDB is not available")

    async def update_one(self, *args: Any, **kwargs: Any) -> Any:
        raise DatabaseUnavailableError("MongoDB is not available")

    def find(self, *args: Any, **kwargs: Any) -> Any:
        raise DatabaseUnavailableError("MongoDB is not available")

    async def delete_many(self, *args: Any, **kwargs: Any) -> Any:
        raise DatabaseUnavailableError("MongoDB is not available")


class UnavailableDatabase:
    """Sentinel used in production when MongoDB is configured but unreachable.

    Unlike MockDatabase, every collection access raises so requests fail
    loudly (503) instead of appearing to succeed without real persistence.
    """

    def __init__(self) -> None:
        self.newsletter = _UnavailableCollection()
        self.enrollment = _UnavailableCollection()
        self.inquiry = _UnavailableCollection()
        self.app_locks = _UnavailableCollection()
        self.admissions = _UnavailableCollection()


def _is_placeholder_mongo_url(url: str) -> bool:
    """Detect literal template/example MONGO_URL values only.

    Must NOT reject legitimate credentials/hostnames that merely contain
    words like "username"/"password", or normal *.mongodb.net Atlas hosts —
    only exact placeholder patterns copied from docs/.env.example.
    """
    stripped = url.strip()
    if not stripped:
        return True
    if "<" in stripped or ">" in stripped or "..." in stripped:
        return True
    lowered = stripped.lower()
    if "//user:pass@" in lowered or "//username:password@" in lowered:
        return True
    if "://cluster.mongodb.net" in lowered or "@cluster.mongodb.net" in lowered:
        return True
    if "://example.com" in lowered or "@example.com" in lowered:
        return True
    return False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # startup_db / shutdown_db_client are defined below; they are looked up
    # when the app starts, not at import time.
    await startup_db()
    tasks = [asyncio.create_task(_database_reconnect_loop()), asyncio.create_task(_newsletter_auto_sync_loop())]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await shutdown_db_client()


app = FastAPI(title="Tiny Explorers API", lifespan=lifespan)
api_router = APIRouter(prefix="/api")

def client_ip_key(request: Request) -> str:
    """Rate-limit key: the real client IP, honoring only trusted proxy hops."""
    if TRUSTED_PROXY_HOPS > 0:
        forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
        if len(forwarded) >= TRUSTED_PROXY_HOPS:
            return forwarded[-TRUSTED_PROXY_HOPS]
    return get_remote_address(request)


# Limits are kept in memory per instance — adequate for this site's traffic
# and Cloud Run instance counts; see PRODUCTION_READINESS.md (H3).
limiter = Limiter(key_func=client_ip_key)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

client: Optional[AsyncIOMotorClient] = None
db: Any = MockDatabase()
# One of: "not_configured" (dev fallback), "connected", "unavailable" (configured but unreachable).
mongo_status: str = "not_configured"
# Error class (and server error code) from the last failed connection attempt; never the message.
mongo_error: Optional[str] = None
# Coarse, public cause of an unavailable database: "auth", "network", "dns" or "other".
mongo_issue: Optional[str] = None


def _classify_mongo_error(exc: Exception) -> str:
    name = type(exc).__name__
    text = str(exc).lower()
    if name == "OperationFailure" and getattr(exc, "code", None) in (8000, 18, 13):
        return "auth"
    if name == "ConfigurationError" or "dns" in text or "srv" in text:
        return "dns"
    if name in ("ServerSelectionTimeoutError", "NetworkTimeout", "AutoReconnect", "ConnectionFailure"):
        return "network"
    return "other"


@app.exception_handler(DatabaseUnavailableError)
async def handle_database_unavailable(request: Request, exc: DatabaseUnavailableError) -> JSONResponse:
    logger.error("Database unavailable while handling %s %s", request.method, request.url.path)
    return JSONResponse(status_code=503, content={"detail": "Service temporarily unavailable. Please try again shortly."})


@app.exception_handler(PyMongoError)
async def handle_pymongo_error(request: Request, exc: PyMongoError) -> JSONResponse:
    # Log the exception type/message only — pymongo error strings do not include
    # credentials, and MONGO_URL itself is never interpolated here.
    logger.error(
        "MongoDB operation failed for %s %s (%s): %s",
        request.method,
        request.url.path,
        type(exc).__name__,
        exc,
    )
    return JSONResponse(status_code=503, content={"detail": "Service temporarily unavailable. Please try again shortly."})


# (collection, keys, options). The unique newsletter email index is what makes
# duplicate signups impossible even when two requests race past the
# find_one() check in subscribe_newsletter.
INDEXES = [
    ("newsletter", [("email", 1)], {"unique": True, "name": "email_unique"}),
    ("newsletter", [("status", 1)], {"name": "status"}),
    ("newsletter", [("created_at", -1)], {"name": "created_at_desc"}),
    ("newsletter", [("unsubscribe_token_hash", 1)], {"name": "unsubscribe_token_hash", "sparse": True}),
    ("enrollment", [("created_at", -1)], {"name": "created_at_desc"}),
    ("inquiry", [("created_at", -1)], {"name": "created_at_desc"}),
    ("admissions", [("created_at", -1)], {"name": "created_at_desc"}),
    ("app_locks", [("name", 1)], {"unique": True, "name": "name_unique"}),
]


async def ensure_indexes(database: Any) -> bool:
    """Create indexes idempotently. Never prevents startup.

    Returns False if any index could not be created (e.g. existing duplicate
    newsletter emails block the unique index) — the API still serves
    requests and the application-level duplicate check still applies.
    """
    ok = True
    for collection, keys, options in INDEXES:
        try:
            await database[collection].create_index(keys, **options)
        except Exception as exc:  # noqa: BLE001 - index setup must never block startup
            ok = False
            logger.error(
                "Could not create index %s on %s (%s): %s. If this is the unique newsletter "
                "email index, remove duplicate subscriber records and restart.",
                options.get("name"),
                collection,
                type(exc).__name__,
                exc,
            )
    return ok


async def startup_db() -> None:
    global client, db, mongo_status, mongo_error, mongo_issue

    logger.setLevel(LOG_LEVEL)
    logger.info("Starting Tiny Explorers API in %s mode", ENVIRONMENT)
    logger.info("Configured CORS origins: %s", CORS_ORIGINS)

    if _is_placeholder_mongo_url(MONGO_URL):
        if ENVIRONMENT == "production":
            raise RuntimeError(
                "MONGO_URL is not configured (placeholder detected) while ENVIRONMENT=production. "
                "Refusing to start with non-persistent in-memory storage in production — "
                "set a real MONGO_URL or explicitly set ENVIRONMENT=development to allow the fallback."
            )
        logger.warning(
            "MONGO_URL is not configured for MongoDB access. "
            "The backend will run in local fallback mode without persistent storage."
        )
        db = MockDatabase()
        mongo_status = "not_configured"
        return

    new_client = AsyncIOMotorClient(MONGO_URL, serverSelectionTimeoutMS=5000)
    try:
        await new_client.admin.command("ping")
        client = new_client
        db = client[DB_NAME]
        mongo_error = None
        mongo_issue = None
        mongo_status = "connected"
        logger.info("Connected to MongoDB database %s", DB_NAME)
        await ensure_indexes(db)
    except PyMongoError as exc:
        # Never interpolate MONGO_URL itself here — only the exception, whose
        # message never includes credentials.
        logger.error(
            "MongoDB connectivity check failed (%s): %s. "
            "This is commonly caused by Atlas Network Access/IP allowlist, DNS, "
            "or credential/auth configuration outside this application.",
            type(exc).__name__,
            exc,
        )
        new_client.close()
        client = None
        mongo_status = "unavailable"
        code = getattr(exc, "code", None)
        mongo_error = type(exc).__name__ + (f" (code {code})" if code is not None else "")
        mongo_issue = _classify_mongo_error(exc)
        if ENVIRONMENT == "production":
            # Never silently serve requests as if persistence worked — every
            # collection access will raise instead of appearing to succeed.
            db = UnavailableDatabase()
        else:
            logger.warning("Continuing with in-memory fallback storage (non-production).")
            db = MockDatabase()


# ---------- Models ----------
class NewsletterCreate(BaseModel):
    email: EmailStr


class NewsletterUnsubscribe(BaseModel):
    email: EmailStr


class NewsletterSelfUnsubscribe(BaseModel):
    token: str = Field(min_length=20, max_length=200)


def _token_hash(token: str) -> str:
    """Legacy random unsubscribe tokens (issued before signed tokens) are stored only as a SHA-256 hash."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class NewsletterEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    email: EmailStr
    status: str = "pending"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EnrollmentCreate(BaseModel):
    parent_name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=40)
    child_age: str = Field(min_length=1, max_length=40)
    program: str = Field(min_length=1, max_length=80)
    start_date: Optional[str] = Field(default=None, max_length=40)
    message: Optional[str] = Field(default=None, max_length=2000)


class EnrollmentEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    parent_name: str
    email: EmailStr
    phone: Optional[str] = None
    child_age: str
    program: str
    start_date: Optional[str] = None
    message: Optional[str] = None
    status: str = "new"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# Inquiry contact methods that staff can only act on with a phone number.
PHONE_CONTACT_METHODS = {"phone", "text message"}


class InquiryCreate(BaseModel):
    parent_name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=40)
    child_age: str = Field(min_length=1, max_length=40)
    contact_method: Optional[str] = Field(default=None, max_length=60)
    message: Optional[str] = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_phone_for_phone_contact(self) -> "InquiryCreate":
        if self.phone is not None:
            self.phone = self.phone.strip() or None
        if (self.contact_method or "").strip().lower() in PHONE_CONTACT_METHODS and not self.phone:
            raise ValueError("A phone number is required when the preferred contact method is phone or text message.")
        return self


class InquiryEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    parent_name: str
    email: EmailStr
    phone: Optional[str] = None
    child_age: str
    contact_method: Optional[str] = None
    message: Optional[str] = None
    status: str = "new"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AdmissionsCreate(BaseModel):
    parent_name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    connect: Optional[str] = Field(default=None, max_length=200)
    child_name: Optional[str] = Field(default=None, max_length=120)
    child_age: Optional[str] = Field(default=None, max_length=40)
    start_timing: Optional[str] = Field(default=None, max_length=200)
    child_focus: Optional[str] = Field(default=None, max_length=2000)
    program: str = Field(min_length=1, max_length=80)
    interest: Optional[str] = Field(default=None, max_length=200)


class AdmissionsEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    parent_name: str
    email: EmailStr
    connect: Optional[str] = None
    child_name: Optional[str] = None
    child_age: Optional[str] = None
    start_timing: Optional[str] = None
    child_focus: Optional[str] = None
    program: str
    interest: Optional[str] = None
    status: str = "new"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ---------- Auth ----------
async def require_admin(x_admin_key: Optional[str] = Header(default=None)) -> None:
    """Gate admin-only GET endpoints behind a shared secret.

    Fails closed: if ADMIN_API_KEY isn't configured, access is denied rather
    than silently left open (family PII must never be publicly readable).
    """
    if not ADMIN_API_KEY:
        raise HTTPException(status_code=503, detail="Admin access is not configured")
    if not x_admin_key or not secrets.compare_digest(x_admin_key, ADMIN_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing admin key")


# ---------- Routes ----------
@api_router.get("/")
async def root() -> Dict[str, str]:
    return {"service": "Tiny Explorers API", "status": "ok"}


@api_router.get("/health")
async def health() -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "status": "healthy",
        "time": datetime.now(timezone.utc).isoformat(),
        "database": mongo_status,
    }
    if mongo_status == "unavailable" and mongo_issue:
        body["database_issue"] = mongo_issue
    # Coarse newsletter mailing-list state only: no counts, no addresses.
    body["newsletter_sync"] = {k: newsletter_sync_state.get(k) for k in ("status", "last_run")}
    return body


async def _record_resend_sync(email: str, result: str) -> None:
    """Store the Resend sync outcome on the subscriber record (no personal data beyond the record itself)."""
    now = datetime.now(timezone.utc).isoformat()
    done = result in ("synced", "unsubscribed_in_resend")
    fields: Dict[str, Any] = {"resend_sync_status": "synced" if done else "pending", "resend_last_result": result}
    if done:
        fields["resend_synced_at"] = now
        fields["reactivation_pending"] = False
    if result == "unsubscribed_in_resend":
        # The person opted out in Resend (e.g. a Broadcast's unsubscribe link): record it here too.
        fields.update(status="unsubscribed", unsubscribed_at=now, unsubscribe_source="resend", updated_at=now)
    await db.newsletter.update_one({"email": email}, {"$set": fields})


async def _sync_subscriber_to_resend(email: str, reactivate: bool = True) -> str:
    """reactivate=True only for a deliberate sign-up on the website (see resend_audience.subscribe_contact)."""
    result = await resend_audience.subscribe_contact(email, reactivate=reactivate)
    await _record_resend_sync(email, result)
    return result


async def _sync_unsubscribe_to_resend(email: str) -> str:
    result = await resend_audience.unsubscribe_contact(email)
    await _record_resend_sync(email, result)
    return result


@api_router.post("/newsletter", status_code=201)
@limiter.limit("10/minute")
async def subscribe_newsletter(request: Request, payload: NewsletterCreate, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    # Normalize so "Foo@Example.com " and "foo@example.com" are treated as the same subscriber.
    normalized_email = payload.email.strip().lower()

    existing = await db.newsletter.find_one({"email": normalized_email}, {"_id": 0})
    if existing and existing.get("status") != "unsubscribed":
        # Repeat sign-up: no new record and no second welcome email. A deliberate
        # sign-up is still honoured in Resend (re-enables the contact if it was
        # unsubscribed there, or finishes an earlier failed sync). Runs after the
        # response so a slow Resend never delays the visitor.
        background_tasks.add_task(_sync_subscriber_to_resend, normalized_email)
        return {
            "success": True,
            "message": "You're already on our list. See you soon!",
            "already_subscribed": True,
        }

    if existing:
        # Previously unsubscribed and deliberately signing up again on the website:
        # reactivate the same record. reactivation_pending tells the background sync
        # that this person explicitly opted back in, so re-enabling them in Resend is
        # correct even if the immediate sync below fails and is retried later.
        now = datetime.now(timezone.utc).isoformat()
        subscriber_id = existing.get("id") or str(uuid.uuid4())  # every record has one; guard very old rows
        await db.newsletter.update_one(
            {"email": normalized_email},
            {"$set": {
                "id": subscriber_id,
                "status": "subscribed",
                "resubscribed_at": now,
                "reactivation_pending": True,
                "resend_sync_status": "pending",
                "updated_at": now,
            }},
        )
        background_tasks.add_task(_sync_subscriber_to_resend, normalized_email)
        await send_newsletter_welcome(normalized_email, newsletter_tokens.make_token(subscriber_id))
        return {"success": True, "message": "Thanks for subscribing!", "id": subscriber_id}

    entry = NewsletterEntry(email=normalized_email, status="subscribed")

    doc = entry.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()
    doc["updated_at"] = doc["updated_at"].isoformat()
    try:
        result = await db.newsletter.insert_one(doc)
    except DuplicateKeyError:
        # A concurrent request for the same address won the race.
        return {
            "success": True,
            "message": "You're already on our list. See you soon!",
            "already_subscribed": True,
        }
    if not getattr(result, "inserted_id", None):
        raise HTTPException(status_code=500, detail="Could not save subscription")

    # The MongoDB record is saved first; the Resend sync runs after the response
    # and a failure only marks the record for retry by the admin sync.
    background_tasks.add_task(_sync_subscriber_to_resend, normalized_email)
    await send_newsletter_welcome(normalized_email, newsletter_tokens.make_token(entry.id))

    return {"success": True, "message": "Thanks for subscribing!", "id": entry.id}


UNSUBSCRIBE_MESSAGES = {
    "unsubscribed": "You've been unsubscribed. You won't receive any more Tiny Explorers newsletter emails.",
    "already_unsubscribed": "You're already unsubscribed. You won't receive any more Tiny Explorers newsletter emails.",
    "invalid": "This unsubscribe link isn't valid. It may be incomplete or out of date.",
}


async def _find_subscriber_by_token(token: str) -> Optional[Dict[str, Any]]:
    """Resolve a signed (v1) or legacy random token to its record. Never by email address."""
    if newsletter_tokens.is_signed_token(token):
        subscriber_id = newsletter_tokens.verify_token(token)
        if not subscriber_id:
            return None
        return await db.newsletter.find_one({"id": subscriber_id}, {"_id": 0})
    return await db.newsletter.find_one({"unsubscribe_token_hash": _token_hash(token)}, {"_id": 0})


async def _unsubscribe_by_token(token: str, source: str) -> str:
    """Idempotent unsubscribe. Returns "unsubscribed", "already_unsubscribed" or "invalid".

    MongoDB is updated first (the authoritative record), then Resend. If Resend
    fails, the record keeps resend_sync_status "pending" and the background sync
    retries the unsubscribe; it never re-subscribes an unsubscribed record.
    """
    existing = await _find_subscriber_by_token(token)
    if not existing:
        return "invalid"
    email = existing["email"]
    if existing.get("status") == "unsubscribed":
        if existing.get("resend_sync_status") != "synced":
            await _sync_unsubscribe_to_resend(email)
        return "already_unsubscribed"
    now = datetime.now(timezone.utc).isoformat()
    await db.newsletter.update_one(
        {"email": email},
        {"$set": {
            "status": "unsubscribed",
            "unsubscribed_at": now,
            "unsubscribe_source": source,
            "reactivation_pending": False,
            "resend_sync_status": "pending",
            "updated_at": now,
        }},
    )
    await _sync_unsubscribe_to_resend(email)
    return "unsubscribed"


@api_router.get("/newsletter/unsubscribe")
@limiter.limit("30/minute")
async def unsubscribe_link_status(request: Request, token: str = Query(min_length=20, max_length=200)) -> Dict[str, Any]:
    """Read-only check for the unsubscribe page: "subscribed", "unsubscribed" or "invalid".

    Reveals nothing about any email address; the token itself is the secret.
    """
    existing = await _find_subscriber_by_token(token)
    if not existing:
        return {"status": "invalid"}
    return {"status": "unsubscribed" if existing.get("status") == "unsubscribed" else "subscribed"}


@api_router.post("/newsletter/unsubscribe")
@limiter.limit("10/minute")
async def self_unsubscribe(request: Request, payload: NewsletterSelfUnsubscribe) -> Dict[str, Any]:
    """Unsubscribe from the link in a Tiny Explorers email (no login, no admin key).

    Repeating it is safe and returns "already_unsubscribed". Only this one
    operation is possible with a token; it cannot read or change anything else.
    """
    status = await _unsubscribe_by_token(payload.token, source="link")
    return {"success": status != "invalid", "status": status, "message": UNSUBSCRIBE_MESSAGES[status]}


@api_router.post("/newsletter/unsubscribe/one-click")
@limiter.limit("10/minute")
async def one_click_unsubscribe(request: Request, token: str = Query(min_length=20, max_length=200)) -> JSONResponse:
    """RFC 8058 one-click unsubscribe, used by mail apps from the List-Unsubscribe header."""
    status = await _unsubscribe_by_token(token, source="one_click")
    return JSONResponse(
        status_code=400 if status == "invalid" else 200,
        content={"success": status != "invalid", "status": status, "message": UNSUBSCRIBE_MESSAGES[status]},
    )


@api_router.get("/newsletter", response_model=List[NewsletterEntry], dependencies=[Depends(require_admin)])
async def list_newsletter() -> List[NewsletterEntry]:
    rows = await db.newsletter.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    for row in rows:
        for field in ("created_at", "updated_at"):
            if isinstance(row.get(field), str):
                row[field] = datetime.fromisoformat(row[field])
            elif field not in row:
                row[field] = row.get("created_at")
        row.setdefault("status", "pending")
    return rows


@api_router.get("/admin/diagnostics", dependencies=[Depends(require_admin)])
async def admin_diagnostics() -> Dict[str, Any]:
    """Admin-only operational check: database state and Resend contacts access.

    Returns status names and HTTP status codes only, never secrets, hostnames
    or raw error messages.
    """
    return {
        "database": mongo_status,
        "database_error": mongo_error,
        "resend": await resend_audience.diagnose(),
        "newsletter_sync": newsletter_sync_state,
    }


@api_router.post("/admin/newsletter/sync", dependencies=[Depends(require_admin)])
async def sync_newsletter_subscribers() -> Dict[str, Any]:
    """Bring the Resend newsletter segment in line with MongoDB (admin only).

    The backend also runs this automatically after start-up and every few hours
    (see _newsletter_auto_sync_loop); this endpoint runs one batch on demand.
    The old Google Group newsletter sync has been retired: Resend Contacts and
    the "Tiny Explorers Newsletter" segment are the mailing list now.
    """
    return {"success": True, "resend": await _sync_resend_audience()}


RESEND_SYNC_PAUSE_SECONDS = float(os.environ.get("RESEND_SYNC_PAUSE_SECONDS", "0.6"))  # stays under Resend's rate limit
# Records needing a Resend call per sync request, so one request stays well
# inside Cloud Run's request timeout. Call the endpoint again while more_to_do is true.
RESEND_SYNC_BATCH = int(os.environ.get("RESEND_SYNC_BATCH", "100"))


async def _resend_says_unsubscribed(email: str) -> bool:
    unsubscribed = await resend_audience.is_unsubscribed_in_resend(email)
    await db.newsletter.update_one({"email": email}, {"$set": {"resend_checked_at": datetime.now(timezone.utc).isoformat()}})
    return bool(unsubscribed)


async def _sync_resend_audience() -> Dict[str, Any]:
    """Bring the Resend newsletter segment in line with MongoDB (the authoritative record).

    1. Active subscribers (status "subscribed" or "pending") not yet synced are added
       to the segment as subscribed contacts; this also migrates existing subscribers.
    2. Unsubscribed records not yet synced are marked unsubscribed in Resend.
    3. Active subscribers who unsubscribed through a Broadcast's unsubscribe link in
       Resend are marked unsubscribed in MongoDB,
       so an unsubscribe made in Resend is never undone by this sync.
    Never deletes a record.
    """
    summary: Dict[str, Any] = {
        "configured": resend_audience.has_api_key(),
        "segment_found": False,
        "added_or_updated": 0,
        "unsubscribed_in_resend": 0,
        "unsubscribes_imported_from_resend": 0,
        "failed": 0,
        "more_to_do": False,
    }
    if not summary["configured"]:
        return summary
    if not await resend_audience.get_segment_id(create_if_missing=True):
        return summary
    summary["segment_found"] = True

    rows = await db.newsletter.find({}, {"_id": 0}).to_list(5000)
    # Pending work first, then the unsubscribe check of already-synced subscribers,
    # least recently checked first.
    rows.sort(key=lambda r: (r.get("resend_sync_status") == "synced", r.get("resend_checked_at") or ""))
    calls = 0
    for row in rows:
        if calls >= RESEND_SYNC_BATCH:
            summary["more_to_do"] = True
            break
        email = row.get("email")
        status = row.get("status", "pending")
        synced = row.get("resend_sync_status") == "synced"
        if not email:
            continue
        if status == "unsubscribed":
            if synced:
                continue
            result = await _sync_unsubscribe_to_resend(email)
            summary["unsubscribed_in_resend" if result == "synced" else "failed"] += 1
        elif not synced:
            # Never re-enable a contact that opted out in Resend unless this person
            # deliberately signed up again on the website (reactivation_pending).
            result = await resend_audience.subscribe_contact(
                email, create_segment_if_missing=True, reactivate=bool(row.get("reactivation_pending"))
            )
            await _record_resend_sync(email, result)
            if result == "unsubscribed_in_resend":
                summary["unsubscribes_imported_from_resend"] += 1
            else:
                summary["added_or_updated" if result == "synced" else "failed"] += 1
        elif await _resend_says_unsubscribed(email):
            now = datetime.now(timezone.utc).isoformat()
            await db.newsletter.update_one(
                {"email": email},
                {"$set": {"status": "unsubscribed", "unsubscribed_at": now, "unsubscribe_source": "resend", "updated_at": now}},
            )
            summary["unsubscribes_imported_from_resend"] += 1
        calls += 1
        await asyncio.sleep(RESEND_SYNC_PAUSE_SECONDS)
    return summary


# ---------- Background jobs ----------
DB_RECONNECT_SECONDS = float(os.environ.get("DB_RECONNECT_SECONDS", "60"))
NEWSLETTER_SYNC_START_DELAY_SECONDS = float(os.environ.get("NEWSLETTER_SYNC_START_DELAY_SECONDS", "20"))
NEWSLETTER_SYNC_INTERVAL_SECONDS = float(os.environ.get("NEWSLETTER_SYNC_INTERVAL_SECONDS", str(6 * 3600)))
NEWSLETTER_SYNC_RETRY_SECONDS = float(os.environ.get("NEWSLETTER_SYNC_RETRY_SECONDS", "900"))
NEWSLETTER_AUTO_SYNC = os.environ.get("NEWSLETTER_AUTO_SYNC", "true").strip().lower() not in ("0", "false", "no")

# Coarse status of the automatic newsletter sync; "status"/"last_run" are shown on /api/health.
newsletter_sync_state: Dict[str, Any] = {"status": "not_started", "last_run": None, "last_summary": None}


async def _database_reconnect_loop() -> None:
    """If MongoDB was unreachable at start-up, keep retrying instead of staying down until the next deploy."""
    while True:
        await asyncio.sleep(DB_RECONNECT_SECONDS)
        if mongo_status != "unavailable":
            continue
        try:
            await startup_db()
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            logger.error("MongoDB reconnect attempt failed (%s)", type(exc).__name__)


async def _acquire_lock(name: str, seconds: float) -> Optional[str]:
    """Best-effort cross-instance lock in MongoDB; returns a release token, or None if held elsewhere."""
    now = datetime.now(timezone.utc)
    until = (now + timedelta(seconds=seconds)).isoformat()
    existing = await db.app_locks.find_one({"name": name}, {"_id": 0})
    if existing is None:
        try:
            await db.app_locks.insert_one({"name": name, "until": until})
            return until
        except DuplicateKeyError:
            return None
    if existing.get("until", "") > now.isoformat():
        return None
    result = await db.app_locks.update_one({"name": name, "until": existing.get("until")}, {"$set": {"until": until}})
    return until if getattr(result, "matched_count", 0) == 1 else None


async def _release_lock(name: str, token: str) -> None:
    await db.app_locks.update_one({"name": name, "until": token}, {"$set": {"until": datetime.now(timezone.utc).isoformat()}})


async def run_newsletter_sync_until_done(max_batches: int = 50) -> Dict[str, Any]:
    """Run the Resend sync in batches until nothing is left. Used by the automatic loop."""
    now = datetime.now(timezone.utc).isoformat()
    if not resend_audience.has_api_key():
        newsletter_sync_state.update(status="not_configured", last_run=now)
        return newsletter_sync_state
    if mongo_status != "connected":
        newsletter_sync_state.update(status="waiting_for_database", last_run=now)
        return newsletter_sync_state
    token = await _acquire_lock("newsletter_resend_sync", seconds=1800)
    if token is None:
        return newsletter_sync_state  # another instance is running it
    totals: Dict[str, Any] = {}
    try:
        for _ in range(max_batches):
            summary = await _sync_resend_audience()
            for key, value in summary.items():
                if isinstance(value, bool):
                    totals[key] = value
                elif isinstance(value, int):
                    totals[key] = totals.get(key, 0) + value
            if not summary.get("segment_found") or not summary.get("more_to_do"):
                break
    finally:
        await _release_lock("newsletter_resend_sync", token)
    if not totals.get("segment_found"):
        status = "resend_access_denied" if resend_audience.last_segment_status in (401, 403) else "segment_unavailable"
    elif totals.get("failed"):
        status = "partial"
    else:
        status = "ok"
    newsletter_sync_state.update(status=status, last_run=datetime.now(timezone.utc).isoformat(), last_summary=totals)
    logger.info("Newsletter Resend sync finished: %s", status)
    return newsletter_sync_state


async def _newsletter_auto_sync_loop() -> None:
    """Keep the Resend segment in line with MongoDB without anyone handling the admin key:
    migrates existing subscribers after deployment, retries failed syncs and imports
    unsubscribes made through Broadcast links."""
    if not NEWSLETTER_AUTO_SYNC:
        newsletter_sync_state.update(status="disabled")
        return
    await asyncio.sleep(NEWSLETTER_SYNC_START_DELAY_SECONDS)
    while True:
        try:
            state = await run_newsletter_sync_until_done()
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            logger.error("Newsletter Resend sync crashed (%s)", type(exc).__name__)
            newsletter_sync_state.update(status="error", last_run=datetime.now(timezone.utc).isoformat())
            state = newsletter_sync_state
        await asyncio.sleep(NEWSLETTER_SYNC_INTERVAL_SECONDS if state.get("status") == "ok" else NEWSLETTER_SYNC_RETRY_SECONDS)


@api_router.post("/admin/newsletter/unsubscribe", dependencies=[Depends(require_admin)])
async def unsubscribe_newsletter_subscriber(payload: NewsletterUnsubscribe) -> Dict[str, Any]:
    """Staff unsubscribe (requests received by email or phone): MongoDB first, then Resend.

    Subscribers can also unsubscribe themselves with the link in the welcome
    email (/api/newsletter/unsubscribe) or in any Broadcast (Resend).
    """
    normalized_email = payload.email.strip().lower()
    existing = await db.newsletter.find_one({"email": normalized_email}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="No matching subscriber found")

    now = datetime.now(timezone.utc).isoformat()
    await db.newsletter.update_one(
        {"email": normalized_email},
        {"$set": {"status": "unsubscribed", "unsubscribed_at": now, "unsubscribe_source": "admin",
                  "reactivation_pending": False, "resend_sync_status": "pending", "updated_at": now}},
    )
    resend_result = await _sync_unsubscribe_to_resend(normalized_email)

    return {"success": True, "status": "unsubscribed", "resend": resend_result}


@api_router.post("/enrollment", status_code=201)
@limiter.limit("5/minute")
async def submit_enrollment(request: Request, payload: EnrollmentCreate) -> Dict[str, Any]:
    entry = EnrollmentEntry(**payload.model_dump())
    doc = entry.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()

    result = await db.enrollment.insert_one(doc)
    if not getattr(result, "inserted_id", None):
        raise HTTPException(status_code=500, detail="Could not save inquiry")

    await send_enrollment_confirmation(
        parent_email=payload.email,
        parent_name=payload.parent_name,
        inquiry_id=entry.id,
        program=payload.program,
    )

    await send_enrollment_admin_notification(
        parent_name=payload.parent_name,
        parent_email=payload.email,
        phone=payload.phone or "Not provided",
        child_age=payload.child_age,
        program=payload.program,
        inquiry_id=entry.id,
        submitted_at=entry.created_at.strftime("%Y-%m-%d %H:%M UTC"),
    )

    return {
        "success": True,
        "message": "Inquiry received. Our enrollment team will reach out within one business day.",
        "id": entry.id,
    }


@api_router.get("/enrollment", response_model=List[EnrollmentEntry], dependencies=[Depends(require_admin)])
async def list_enrollment() -> List[EnrollmentEntry]:
    rows = await db.enrollment.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    for row in rows:
        if isinstance(row.get("created_at"), str):
            row["created_at"] = datetime.fromisoformat(row["created_at"])
    return rows


@api_router.post("/inquiry", status_code=201)
@limiter.limit("5/minute")
async def submit_inquiry(request: Request, payload: InquiryCreate) -> Dict[str, Any]:
    entry = InquiryEntry(**payload.model_dump())
    doc = entry.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()

    result = await db.inquiry.insert_one(doc)
    if not getattr(result, "inserted_id", None):
        raise HTTPException(status_code=500, detail="Could not save inquiry")

    await send_generic_confirmation(
        parent_email=payload.email,
        parent_name=payload.parent_name,
        reference_id=entry.id,
        context_label="inquiry",
    )

    await send_generic_admin_notification(
        subject_line=f"New General Inquiry: {payload.parent_name}",
        heading="New General Inquiry",
        fields={
            "Parent Name": payload.parent_name,
            "Email": payload.email,
            "Phone": payload.phone,
            "Child Age": payload.child_age,
            "Preferred Contact": payload.contact_method,
            "Message": payload.message,
            "Submitted": entry.created_at.strftime("%Y-%m-%d %H:%M UTC"),
        },
        reference_id=entry.id,
    )

    return {
        "success": True,
        "message": "Your inquiry is ready to be shared with our team.",
        "id": entry.id,
    }


@api_router.get("/inquiry", response_model=List[InquiryEntry], dependencies=[Depends(require_admin)])
async def list_inquiry() -> List[InquiryEntry]:
    rows = await db.inquiry.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    for row in rows:
        if isinstance(row.get("created_at"), str):
            row["created_at"] = datetime.fromisoformat(row["created_at"])
    return rows


@api_router.post("/admissions", status_code=201)
@limiter.limit("5/minute")
async def submit_admissions(request: Request, payload: AdmissionsCreate) -> Dict[str, Any]:
    entry = AdmissionsEntry(**payload.model_dump())
    doc = entry.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()

    result = await db.admissions.insert_one(doc)
    if not getattr(result, "inserted_id", None):
        raise HTTPException(status_code=500, detail="Could not save admissions request")

    await send_generic_confirmation(
        parent_email=payload.email,
        parent_name=payload.parent_name,
        reference_id=entry.id,
        context_label="admissions request",
    )

    await send_generic_admin_notification(
        subject_line=f"New Admissions Request: {payload.parent_name}",
        heading="New Admissions Request",
        fields={
            "Parent Name": payload.parent_name,
            "Email": payload.email,
            "Preferred Contact": payload.connect,
            "Child Name": payload.child_name,
            "Child Age": payload.child_age,
            "Start Timing": payload.start_timing,
            "What Matters Most": payload.child_focus,
            "Program": payload.program,
            "Next Step Interest": payload.interest,
            "Submitted": entry.created_at.strftime("%Y-%m-%d %H:%M UTC"),
        },
        reference_id=entry.id,
    )

    return {
        "success": True,
        "message": "Your admissions request is in. Our team will reach out within one business day.",
        "id": entry.id,
    }


@api_router.get("/admissions", response_model=List[AdmissionsEntry], dependencies=[Depends(require_admin)])
async def list_admissions() -> List[AdmissionsEntry]:
    rows = await db.admissions.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    for row in rows:
        if isinstance(row.get("created_at"), str):
            row["created_at"] = datetime.fromisoformat(row["created_at"])
    return rows


app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=CORS_ALLOW_CREDENTIALS,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if ENVIRONMENT == "production":
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


async def shutdown_db_client() -> None:
    if client is not None:
        client.close()
