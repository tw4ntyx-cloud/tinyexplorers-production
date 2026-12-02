import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import hashlib
import secrets

from dotenv import load_dotenv
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator
from pymongo.errors import DuplicateKeyError, PyMongoError
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.middleware.cors import CORSMiddleware

import google_workspace
import resend_audience
import retention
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
        self.retention_runs = InMemoryCollection()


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
        self.admissions = _UnavailableCollection()
        self.retention_runs = _UnavailableCollection()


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
    try:
        yield
    finally:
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
    global client, db, mongo_status, mongo_error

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

    try:
        client = AsyncIOMotorClient(MONGO_URL, serverSelectionTimeoutMS=5000)
        await client.admin.command("ping")
        db = client[DB_NAME]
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
        client = None
        mongo_status = "unavailable"
        code = getattr(exc, "code", None)
        mongo_error = type(exc).__name__ + (f" (code {code})" if code is not None else "")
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
    """Unsubscribe tokens are stored only as a SHA-256 hash, never in plain text."""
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
async def health() -> Dict[str, str]:
    return {
        "status": "healthy",
        "time": datetime.now(timezone.utc).isoformat(),
        "database": mongo_status,
    }


async def _record_resend_sync(email: str, result: str) -> None:
    """Store the Resend sync outcome on the subscriber record (no personal data beyond the record itself)."""
    now = datetime.now(timezone.utc).isoformat()
    fields: Dict[str, Any] = {"resend_sync_status": "synced" if result == "synced" else "pending", "resend_last_result": result}
    if result == "synced":
        fields["resend_synced_at"] = now
    await db.newsletter.update_one({"email": email}, {"$set": fields})


async def _sync_subscriber_to_resend(email: str) -> str:
    result = await resend_audience.subscribe_contact(email)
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

    unsubscribe_token = secrets.token_urlsafe(32)

    if existing:
        # Previously unsubscribed and deliberately signing up again: reactivate the same record.
        membership_result = await google_workspace.add_subscriber_to_group(normalized_email)
        now = datetime.now(timezone.utc).isoformat()
        await db.newsletter.update_one(
            {"email": normalized_email},
            {"$set": {
                "status": "subscribed" if membership_result in ("added", "already_member") else "pending",
                "unsubscribe_token_hash": _token_hash(unsubscribe_token),
                "resubscribed_at": now,
                "updated_at": now,
            }},
        )
        background_tasks.add_task(_sync_subscriber_to_resend, normalized_email)
        await send_newsletter_welcome(normalized_email, unsubscribe_token)
        return {"success": True, "message": "Thanks for subscribing!", "id": existing.get("id")}

    entry = NewsletterEntry(email=normalized_email)

    # Try to add the subscriber to the Google Group right away. If Google
    # Workspace isn't configured (no credentials yet) or the attempt fails,
    # the record is preserved as "pending" for later retry via the admin
    # sync endpoint — it is never discarded. See docs/google-workspace-newsletter.md.
    membership_result = await google_workspace.add_subscriber_to_group(normalized_email)
    if membership_result in ("added", "already_member"):
        entry.status = "subscribed"

    doc = entry.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()
    doc["updated_at"] = doc["updated_at"].isoformat()
    doc["unsubscribe_token_hash"] = _token_hash(unsubscribe_token)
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
    await send_newsletter_welcome(normalized_email, unsubscribe_token)

    return {"success": True, "message": "Thanks for subscribing!", "id": entry.id}


UNSUBSCRIBE_REPLY = {
    "success": True,
    "message": "If this link belonged to a subscription, it has been cancelled. You will not receive further newsletter emails.",
}


@api_router.post("/newsletter/unsubscribe")
@limiter.limit("10/minute")
async def self_unsubscribe(request: Request, payload: NewsletterSelfUnsubscribe) -> Dict[str, Any]:
    """Self-service unsubscribe from the link in the welcome email.

    Looks the subscriber up by token only, and gives the same reply whether or
    not the token matched, so it cannot be used to discover subscribers.
    """
    token_hash = _token_hash(payload.token)
    existing = await db.newsletter.find_one({"unsubscribe_token_hash": token_hash}, {"_id": 0})
    if existing and existing.get("status") != "unsubscribed":
        await google_workspace.remove_subscriber_from_group(existing["email"])
        now = datetime.now(timezone.utc).isoformat()
        await db.newsletter.update_one(
            {"unsubscribe_token_hash": token_hash},
            {"$set": {"status": "unsubscribed", "unsubscribed_at": now, "unsubscribe_source": "link", "updated_at": now}},
        )
        await _sync_unsubscribe_to_resend(existing["email"])
    return UNSUBSCRIBE_REPLY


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
    }


@api_router.post("/admin/newsletter/sync", dependencies=[Depends(require_admin)])
async def sync_pending_newsletter_subscribers() -> Dict[str, Any]:
    """Retry Google Group membership for subscribers still marked "pending".

    Admin-only (same shared-secret gate as the other admin GET endpoints).
    Safe to call repeatedly or from a future scheduled job — it only ever
    touches records whose status is "pending" and never removes a record.
    """
    pending = await db.newsletter.find({"status": "pending"}, {"_id": 0}).to_list(1000)

    subscribed = 0
    still_pending = 0
    not_configured = False

    for row in pending:
        result = await google_workspace.add_subscriber_to_group(row["email"])
        if result in ("added", "already_member"):
            await db.newsletter.update_one(
                {"id": row["id"]},
                {"$set": {"status": "subscribed", "updated_at": datetime.now(timezone.utc).isoformat()}},
            )
            subscribed += 1
        else:
            if result == "not_configured":
                not_configured = True
            still_pending += 1

    return {
        "success": True,
        "checked": len(pending),
        "subscribed": subscribed,
        "still_pending": still_pending,
        "google_workspace_configured": not not_configured,
        "google_workspace_auth_mode": google_workspace.configured_auth_mode(),
        "resend": await _sync_resend_audience(),
    }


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
       Resend are marked unsubscribed in MongoDB (and removed from the Google Group),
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
            result = await resend_audience.subscribe_contact(email, create_segment_if_missing=True)
            await _record_resend_sync(email, result)
            summary["added_or_updated" if result == "synced" else "failed"] += 1
        elif await _resend_says_unsubscribed(email):
            now = datetime.now(timezone.utc).isoformat()
            await google_workspace.remove_subscriber_from_group(email)
            await db.newsletter.update_one(
                {"email": email},
                {"$set": {"status": "unsubscribed", "unsubscribed_at": now, "unsubscribe_source": "resend", "updated_at": now}},
            )
            summary["unsubscribes_imported_from_resend"] += 1
        calls += 1
        await asyncio.sleep(RESEND_SYNC_PAUSE_SECONDS)
    return summary


@api_router.post("/admin/newsletter/unsubscribe", dependencies=[Depends(require_admin)])
async def unsubscribe_newsletter_subscriber(payload: NewsletterUnsubscribe) -> Dict[str, Any]:
    """Mark a subscriber unsubscribed and best-effort remove them from the Google Group.

    Admin-only for now: there is no public unsubscribe endpoint yet. See
    docs/google-workspace-newsletter.md for the recommended secure,
    token-based self-service unsubscribe flow to build before exposing this
    publicly. This endpoint exists so staff have a safe interim way to honor
    unsubscribe requests (e.g. received by email or phone).
    """
    normalized_email = payload.email.strip().lower()
    existing = await db.newsletter.find_one({"email": normalized_email}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="No matching subscriber found")

    await google_workspace.remove_subscriber_from_group(normalized_email)

    now = datetime.now(timezone.utc).isoformat()
    await db.newsletter.update_one(
        {"email": normalized_email},
        {"$set": {"status": "unsubscribed", "unsubscribed_at": now, "unsubscribe_source": "admin", "updated_at": now}},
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


# Enquiry outcome workflow (docs/RETENTION_DESIGN.md; Owner Review Package Doc 02).
# Staff record what happened to each enquiry. Only "not_proceeding" can ever
# make a record eligible for the retention clean-up; a record left at "new"
# is never treated as a decision.
ENQUIRY_STATUSES = ("new", "contacted", "toured", "enrolled", "not_proceeding", "keep", "legal_hold")


class EnquiryStatusUpdate(BaseModel):
    status: str

    @model_validator(mode="after")
    def _known_status(self) -> "EnquiryStatusUpdate":
        if self.status not in ENQUIRY_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(ENQUIRY_STATUSES)}")
        return self


@api_router.post("/admin/enquiries/{kind}/{enquiry_id}/status", dependencies=[Depends(require_admin)])
async def set_enquiry_status(kind: str, enquiry_id: str, payload: EnquiryStatusUpdate) -> Dict[str, Any]:
    """Record an enquiry's outcome. Keeps a dated history of statuses (no personal data)."""
    if kind not in retention.ENQUIRY_COLLECTIONS:
        raise HTTPException(status_code=404, detail="Unknown enquiry type")
    collection = getattr(db, kind)
    existing = await collection.find_one({"id": enquiry_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Enquiry not found")
    now = datetime.now(timezone.utc).isoformat()
    history = list(existing.get("status_history") or [])
    history.append({"status": payload.status, "at": now})
    await collection.update_one(
        {"id": enquiry_id},
        {"$set": {"status": payload.status, "status_updated_at": now, "status_history": history}},
    )
    return {"success": True, "id": enquiry_id, "status": payload.status, "status_updated_at": now}


class RetentionRunRequest(BaseModel):
    dry_run: bool = True


@api_router.post("/admin/retention/run", dependencies=[Depends(require_admin)])
async def run_retention(payload: RetentionRunRequest) -> Dict[str, Any]:
    """Report (and, only when explicitly enabled, apply) the six-month enquiry retention rule.

    Dry run by default. A real run still deletes nothing unless
    RETENTION_DELETE_ENABLED=true and records are explicitly marked as
    non-enrolling. Not scheduled anywhere; see docs/RETENTION_DESIGN.md.
    """
    return await retention.run(db, dry_run=payload.dry_run)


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
