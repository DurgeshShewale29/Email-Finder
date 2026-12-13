from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"

_DEFAULT_CORS = (
    "http://localhost:5173,"
    "http://127.0.0.1:5173,"
    "http://localhost:4173,"
    "http://127.0.0.1:4173,"
    "http://localhost:5174,"
    "http://127.0.0.1:5174"
)


class Settings(BaseModel):
    # emailable | abstract | none
    email_verifier_provider: str = "none"
    email_verifier_api_key: str | None = None
    hunter_api_key: str | None = None
    # Prefer API when local SMTP is blocked/inconclusive
    prefer_api_verifier: bool = True
    smtp_timeout_seconds: float = 8.0
    public_search_enabled: bool = True
    public_search_max_results: int = 12
    role_email_probe: bool = True
    whois_lookup: bool = True
    sitemap_scan: bool = True
    # Production / abuse controls
    cors_origins: list[str] = []
    api_access_key: str | None = None
    trust_proxy: bool = False
    rate_limit_find: int = 10
    rate_limit_verify: int = 20
    rate_limit_window_sec: int = 60
    max_verifications_per_find: int = 28
    max_pattern_verify: int = 12


def get_settings() -> Settings:
    # Reload .env each call so key changes apply without fighting stale cache
    load_dotenv(_ENV_PATH, override=True)
    provider = (os.getenv("EMAIL_VERIFIER_PROVIDER") or "none").strip().lower()
    if provider not in {"emailable", "abstract", "none"}:
        provider = "none"

    cors_raw = (os.getenv("CORS_ORIGINS") or _DEFAULT_CORS).strip()
    cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]

    return Settings(
        email_verifier_provider=provider,
        email_verifier_api_key=(os.getenv("EMAIL_VERIFIER_API_KEY") or "").strip()
        or None,
        hunter_api_key=(os.getenv("HUNTER_API_KEY") or "").strip() or None,
        prefer_api_verifier=(os.getenv("PREFER_API_VERIFIER", "true").lower() != "false"),
        smtp_timeout_seconds=float(os.getenv("SMTP_TIMEOUT_SECONDS", "8")),
        public_search_enabled=(os.getenv("PUBLIC_SEARCH_ENABLED", "true").lower() != "false"),
        public_search_max_results=int(os.getenv("PUBLIC_SEARCH_MAX_RESULTS", "12")),
        role_email_probe=(os.getenv("ROLE_EMAIL_PROBE", "true").lower() != "false"),
        whois_lookup=(os.getenv("WHOIS_LOOKUP", "true").lower() != "false"),
        sitemap_scan=(os.getenv("SITEMAP_SCAN", "true").lower() != "false"),
        cors_origins=cors_origins,
        api_access_key=(os.getenv("API_ACCESS_KEY") or "").strip() or None,
        trust_proxy=(os.getenv("TRUST_PROXY", "false").lower() == "true"),
        rate_limit_find=int(os.getenv("RATE_LIMIT_FIND", "10")),
        rate_limit_verify=int(os.getenv("RATE_LIMIT_VERIFY", "20")),
        rate_limit_window_sec=int(os.getenv("RATE_LIMIT_WINDOW_SEC", "60")),
        max_verifications_per_find=int(os.getenv("MAX_VERIFICATIONS_PER_FIND", "28")),
        max_pattern_verify=int(os.getenv("MAX_PATTERN_VERIFY", "12")),
    )
