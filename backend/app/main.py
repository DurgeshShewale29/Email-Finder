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

app = FastAPI(
    title="Email Finder",
    description=(
        "Find and verify emails/phones from company websites, LinkedIn, or Instagram. "
        "Accuracy comes from page extraction + public search + pattern inference + "
        "MX/SMTP checks with optional API fallback."
    ),
    version="1.3.1",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Simple per-IP rate limit for probing endpoints (abuse mitigation)
_RATE_LIMIT = 30  # requests
_RATE_WINDOW_SEC = 60
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    if request.url.path in {"/api/find", "/api/verify"}:
        client_host = request.client.host if request.client else "unknown"
        now = time.monotonic()
        bucket = _rate_buckets[client_host]
        while bucket and now - bucket[0] > _RATE_WINDOW_SEC:
            bucket.popleft()
        if len(bucket) >= _RATE_LIMIT:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Try again shortly."},
            )
        bucket.append(now)
    return await call_next(request)


@app.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        version="1.3.1",
        api_verifier=(
            settings.email_verifier_provider if api_verifier_configured() else "none"
        ),
        public_search=settings.public_search_enabled,
    )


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
