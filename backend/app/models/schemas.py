from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SourceType(str, Enum):
    WEBSITE = "website"
    LINKEDIN = "linkedin"
    INSTAGRAM = "instagram"
    PATTERN = "pattern"
    PUBLIC_PAGE = "public_page"
    PUBLIC_SEARCH = "public_search"
    ROLE = "role"
    WHOIS = "whois"
    HUNTER = "hunter"
    SITEMAP = "sitemap"


class VerificationStatus(str, Enum):
    VALID = "valid"
    INVALID = "invalid"
    CATCH_ALL = "catch_all"
    UNKNOWN = "unknown"
    RISKY = "risky"


class FindRequest(BaseModel):
    url: str | None = Field(
        None, description="Company website, LinkedIn, or Instagram URL"
    )
    full_name: str | None = Field(
        None, description="Person name for personal email inference"
    )
    ceo_name: str | None = Field(
        None, description="Optional CEO full name for pattern email guesses"
    )
    hr_name: str | None = Field(
        None, description="Optional HR contact full name for pattern email guesses"
    )
    company_name: str | None = Field(
        None, description="Company name — used to resolve domain when missing"
    )
    company_domain: str | None = Field(
        None, description="Optional override if domain cannot be inferred"
    )
    max_pages: int = Field(8, ge=1, le=20)
    verify_smtp: bool = Field(True, description="Run MX + SMTP / API mailbox checks")
    public_search: bool = Field(
        True, description="Search public web sources for emails/phones"
    )

    @model_validator(mode="after")
    def require_input(self) -> FindRequest:
        has_url = bool(self.url and self.url.strip())
        person = (self.full_name or "").strip()
        company = (self.company_domain or "").strip() or (self.company_name or "").strip()
        if not has_url and not (person and company):
            raise ValueError(
                "Provide a URL, or a person name with company domain/name"
            )
        return self


class ContactHit(BaseModel):
    value: str
    type: Literal["email", "phone"]
    confidence: float = Field(..., ge=0, le=100)
    status: VerificationStatus | None = None
    # personal = lookup person; ceo/hr = leadership/HR; company = other role inbox; other = noise
    kind: Literal["personal", "ceo", "hr", "company", "other"] = "other"
    sources: list[str] = Field(default_factory=list)
    source_types: list[SourceType] = Field(default_factory=list)
    pattern: str | None = None
    notes: list[str] = Field(default_factory=list)


class FindResponse(BaseModel):
    input_url: str | None = None
    resolved_domain: str | None = None
    person_name: str | None = None
    company_name: str | None = None
    source_kind: str | None = None
    lookup_target: str | None = None
    emails: list[ContactHit] = Field(default_factory=list)
    personal_emails: list[ContactHit] = Field(default_factory=list)
    ceo_emails: list[ContactHit] = Field(default_factory=list)
    hr_emails: list[ContactHit] = Field(default_factory=list)
    company_emails: list[ContactHit] = Field(default_factory=list)
    other_emails: list[ContactHit] = Field(default_factory=list)
    phones: list[ContactHit] = Field(default_factory=list)
    pages_scanned: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    summary: str | None = None
    verification_backend: str | None = None


class VerifyRequest(BaseModel):
    email: str
    check_smtp: bool = True


class VerifyResponse(BaseModel):
    email: str
    syntax_ok: bool
    has_mx: bool
    is_catch_all: bool | None = None
    status: VerificationStatus
    confidence: float
    mx_hosts: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    verification_method: str | None = None


class HealthResponse(BaseModel):
    status: str
    version: str
    api_verifier: str
    public_search: bool
