from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from app.services.crawler import normalize_url, registrable_domain
from app.services.extractors import extract_emails_from_html, extract_phones_from_html
from app.services.net_safety import is_company_mail_domain, is_safe_http_url, safe_get

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


@dataclass
class SocialProfile:
    platform: str
    url: str
    display_name: str | None = None
    company_name: str | None = None
    headline: str | None = None
    bio: str | None = None
    website: str | None = None
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def detect_source(url: str) -> str:
    host = (urlparse(normalize_url(url)).hostname or "").lower()
    if "linkedin.com" in host:
        return "linkedin"
    if "instagram.com" in host:
        return "instagram"
    return "website"


def _meta(soup: BeautifulSoup, *keys: str) -> str | None:
    for key in keys:
        tag = soup.find("meta", property=key) or soup.find("meta", attrs={"name": key})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return None


def _first_external_link(soup: BeautifulSoup, exclude_hosts: tuple[str, ...]) -> str | None:
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href.startswith("http"):
            continue
        host = (urlparse(href).hostname or "").lower()
        if any(ex in host for ex in exclude_hosts):
            continue
        return href
    return None


async def fetch_html(url: str) -> tuple[str | None, str | None]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml",
    }
    try:
        if not is_safe_http_url(url):
            return None, "Blocked unsafe URL"
        async with httpx.AsyncClient(headers=headers, timeout=15.0) as client:
            response = await safe_get(client, url)
            if response.status_code >= 400:
                return None, f"HTTP {response.status_code}"
            return response.text, None
    except httpx.HTTPError as exc:
        return None, str(exc)


async def parse_linkedin(url: str) -> SocialProfile:
    url = normalize_url(url)
    profile = SocialProfile(platform="linkedin", url=url)
    html, error = await fetch_html(url)
    if error or not html:
        profile.warnings.append(
            error
            or "LinkedIn blocked the public fetch. Paste the person's name and company website for pattern + SMTP verification."
        )
        # Best-effort parse of URL slug as name (strip trailing LinkedIn id)
        path = urlparse(url).path.strip("/").split("/")
        if len(path) >= 2 and path[0] in ("in", "pub"):
            segments = [s for s in path[1].split("-") if s]
            # LinkedIn often appends an alphanumeric id: rinki-kumari-1b6937215
            if len(segments) >= 2 and re.fullmatch(r"[a-z0-9]{5,}", segments[-1], re.I):
                segments = segments[:-1]
            if segments and not (len(segments) == 1 and segments[0].isdigit()):
                profile.display_name = " ".join(p.capitalize() for p in segments)
                profile.warnings.append(
                    f"Inferred name from LinkedIn URL slug: {profile.display_name}"
                )
        return profile

    soup = BeautifulSoup(html, "lxml")
    title = _meta(soup, "og:title", "twitter:title") or (
        soup.title.get_text(strip=True) if soup.title else None
    )
    description = _meta(soup, "og:description", "description")

    if title:
        # Typical: "Jane Doe - Title - Company | LinkedIn"
        clean = re.sub(r"\s*\|\s*LinkedIn.*$", "", title, flags=re.I).strip()
        parts = [p.strip() for p in re.split(r"\s+-\s+", clean) if p.strip()]
        if parts:
            profile.display_name = parts[0]
        if len(parts) >= 2:
            profile.headline = parts[1]
        if len(parts) >= 3:
            profile.company_name = parts[2]

    profile.bio = description
    profile.emails = extract_emails_from_html(html, url)
    profile.phones = extract_phones_from_html(html)
    profile.website = _first_external_link(
        soup, exclude_hosts=("linkedin.com", "lnkd.in", "microsoft.com")
    )

    if "sign in" in (html or "").lower() and not profile.emails:
        profile.warnings.append(
            "LinkedIn requires login for full profiles. Using public metadata + URL inference only."
        )

    return profile


async def parse_instagram(url: str) -> SocialProfile:
    url = normalize_url(url)
    profile = SocialProfile(platform="instagram", url=url)
    html, error = await fetch_html(url)
    if error or not html:
        profile.warnings.append(
            error
            or "Instagram blocked the public fetch. Use the website field or provide a company domain."
        )
        path = urlparse(url).path.strip("/").split("/")
        if path and path[0] and path[0] not in ("p", "reel", "stories"):
            profile.display_name = path[0]
        return profile

    soup = BeautifulSoup(html, "lxml")
    title = _meta(soup, "og:title", "twitter:title") or (
        soup.title.get_text(strip=True) if soup.title else None
    )
    description = _meta(soup, "og:description", "description")

    if title:
        # "@handle • Instagram photos and videos" or "Name (@handle)"
        # Never treat the Instagram handle as company_name (wrong Clearbit lookups)
        m = re.search(r"(.+?)\s*\(@([^)]+)\)", title)
        if m:
            profile.display_name = m.group(1).strip()
        else:
            handle = title.split("•")[0].strip().lstrip("@")
            profile.display_name = handle

    profile.bio = description
    text_blob = " ".join(filter(None, [title, description, html]))
    profile.emails = extract_emails_from_html(text_blob, url)
    profile.phones = extract_phones_from_html(text_blob)

    # Link in bio / external site often appears as og:url alternate or anchor
    profile.website = _first_external_link(
        soup, exclude_hosts=("instagram.com", "cdninstagram.com", "facebook.com", "meta.com")
    )

    # Try to pull URL-looking tokens from bio
    if profile.bio and not profile.website:
        url_match = re.search(r"(https?://[^\s]+|www\.[^\s]+)", profile.bio)
        if url_match:
            profile.website = normalize_url(url_match.group(1))

    if "login" in (html or "").lower() and not profile.emails:
        profile.warnings.append(
            "Instagram limited public HTML. Bio/link-in-bio may be incomplete without login."
        )

    return profile


async def resolve_profile(url: str) -> SocialProfile | None:
    source = detect_source(url)
    if source == "linkedin":
        return await parse_linkedin(url)
    if source == "instagram":
        return await parse_instagram(url)
    return None


def domain_from_website(website: str | None) -> str | None:
    if not website:
        return None
    return registrable_domain(website)


def social_guidance(
    platform: str,
    *,
    has_name: bool,
    has_domain: bool,
    has_website: bool,
) -> list[str]:
    tips: list[str] = []
    if platform in {"linkedin", "instagram"}:
        tips.append(
            f"{platform.title()} profiles are often login-walled. "
            "Best accuracy: person name + company domain."
        )
        if not has_name:
            tips.append("Add the person's full name to generate and verify email patterns.")
        if not has_domain and not has_website:
            tips.append(
                "Add company domain (e.g. acme.com) or company name so we can resolve the mail domain."
            )
    return tips


async def enrich_social_domain(profile: SocialProfile) -> str | None:
    """Try website first, then real company-name domain suggestion (never display name/handle)."""
    from app.services.public_sources import suggest_company_domain

    domain = domain_from_website(profile.website)
    if domain and is_company_mail_domain(domain):
        return domain
    if domain and not is_company_mail_domain(domain):
        profile.warnings.append(
            f"Ignored non-company website domain ({domain}); provide company domain manually."
        )

    query = (profile.company_name or "").strip().lstrip("@")
    if not query:
        return None
    # Single-token Instagram values are handles, not companies
    if profile.platform == "instagram" and " " not in query:
        return None

    suggested = await suggest_company_domain(query)
    if suggested and is_company_mail_domain(suggested):
        profile.warnings.append(f"Resolved likely company domain via lookup: {suggested}")
        return suggested
    return None
