from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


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


def get_settings() -> Settings:
    # Reload .env each call so key changes apply without fighting stale cache
    load_dotenv(_ENV_PATH, override=True)
    provider = (os.getenv("EMAIL_VERIFIER_PROVIDER") or "none").strip().lower()
    if provider not in {"emailable", "abstract", "none"}:
        provider = "none"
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
    )
