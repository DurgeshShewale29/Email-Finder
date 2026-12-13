from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# Load backend/.env before settings are read
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from app.config import get_settings
from app.models.schemas import (
    FindRequest,
    FindResponse,
    HealthResponse,
    VerifyRequest,
    VerifyResponse,
)
from app.services.api_verifier import api_verifier_configured
from app.services.finder import find_contacts
from app.services.verifier import verify_email

logger = logging.getLogger("email_finder")

_APP_VERSION = "1.3.2"

app = FastAPI(
    title="Email Finder",
    description=(
        "Find and verify emails/phones from company websites, LinkedIn, or Instagram. "
        "Accuracy comes from page extraction + public search + pattern inference + "
        "MX/SMTP checks with optional API fallback."
    ),
    version=_APP_VERSION,
)

_settings_boot = get_settings()
# Allow configured origins + any *.vercel.app (production + preview deploys)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings_boot.cors_origins or ["http://127.0.0.1:5173"],
    allow_origin_regex=r"https://([a-z0-9-]+\.)+vercel\.app",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*", "X-API-Key", "Authorization"],
)

_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    settings = get_settings()
    if settings.trust_proxy:
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def _check_api_key(request: Request) -> JSONResponse | None:
    settings = get_settings()
    expected = settings.api_access_key
    if not expected:
        return None
    header_key = (request.headers.get("x-api-key") or "").strip()
    auth = (request.headers.get("authorization") or "").strip()
    bearer = ""
    if auth.lower().startswith("bearer "):
        bearer = auth[7:].strip()
    provided = header_key or bearer
    if provided != expected:
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid or missing API key"},
        )
    return None


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    path = request.url.path
    if path in {"/api/find", "/api/verify"}:
        denied = _check_api_key(request)
        if denied is not None:
            return denied

        settings = get_settings()
        limit = (
            settings.rate_limit_find
            if path == "/api/find"
            else settings.rate_limit_verify
        )
        window = settings.rate_limit_window_sec
        client_host = _client_ip(request)
        key = f"{path}:{client_host}"
        now = time.monotonic()
        bucket = _rate_buckets[key]
        while bucket and now - bucket[0] > window:
            bucket.popleft()
        if len(bucket) >= limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Try again shortly."},
            )
        bucket.append(now)
    return await call_next(request)


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "service": "SignalFind",
        "health": "/api/health",
        "docs": "/docs",
    }


@app.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        version=_APP_VERSION,
        api_verifier=(
            settings.email_verifier_provider if api_verifier_configured() else "none"
        ),
        public_search=settings.public_search_enabled,
    )


@app.get("/api/suggest-domain")
async def suggest_domain(q: str = "") -> dict[str, str | None]:
    """Resolve a company name (e.g. Xoriant) to a mail domain (xoriant.com)."""
    query = (q or "").strip()
    if not query or len(query) < 2:
        raise HTTPException(status_code=400, detail="q is required")
    from app.services.public_sources import suggest_company_domain

    domain = await suggest_company_domain(query)
    return {"query": query, "domain": domain}


@app.post("/api/find", response_model=FindResponse)
async def find(payload: FindRequest) -> FindResponse:
    try:
        return await find_contacts(payload)
    except HTTPException:
        raise
    except Exception:
        logger.exception("find failed")
        raise HTTPException(status_code=500, detail="Internal server error") from None


@app.post("/api/verify", response_model=VerifyResponse)
async def verify(payload: VerifyRequest) -> VerifyResponse:
    if not payload.email or "@" not in payload.email:
        raise HTTPException(status_code=400, detail="valid email is required")
    try:
        return await verify_email(payload.email, check_smtp=payload.check_smtp)
    except HTTPException:
        raise
    except Exception:
        logger.exception("verify failed")
        raise HTTPException(status_code=500, detail="Internal server error") from None
