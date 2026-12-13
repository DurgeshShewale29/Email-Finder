from __future__ import annotations

import re
from dataclasses import dataclass, field

import httpx

from app.config import get_settings
from app.services.extractors import extract_emails_from_html, extract_phones_from_html
from app.services.net_safety import email_matches_domain, is_safe_http_url, safe_get
from app.services.patterns import split_name

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

ROLE_LOCALS = (
    "info",
    "contact",
    "hello",
    "support",
    "sales",
    "marketing",
    "press",
    "media",
    "pr",
    "careers",
    # CEO / leadership title inboxes
    "ceo",
    "chief",
    "executive",
    "founder",
    "cofounder",
    # HR / people title inboxes
    "hr",
    "humanresources",
    "people",
    "peopleops",
    "talent",
    "jobs",
    "recruiting",
    "admin",
    "office",
    "enquiries",
    "inquiry",
    "help",
    "team",
    "partners",
    "investor",
    "ir",
)

# Keep title guesses tight — noisy locals stay in ROLE_LOCALS as company inboxes
CEO_TITLE_LOCALS = ("ceo", "founder")
HR_TITLE_LOCALS = ("hr", "humanresources", "talent")


def ceo_hr_title_candidates(domain: str) -> list[tuple[str, str, str]]:
    """Return (email, pattern, kind) for CEO/HR title mailboxes."""
    domain = domain.lower().strip().lstrip("@")
    out: list[tuple[str, str, str]] = []
    for local in CEO_TITLE_LOCALS:
        out.append((f"{local}@{domain}", f"role:{local}", "ceo"))
    for local in HR_TITLE_LOCALS:
        out.append((f"{local}@{domain}", f"role:{local}", "hr"))
    return out


@dataclass
class ExtraHit:
    emails: dict[str, list[str]] = field(default_factory=dict)
    phones: dict[str, list[str]] = field(default_factory=dict)
    preferred_pattern: str | None = None
    warnings: list[str] = field(default_factory=list)


_WHOIS_NOISE_LOCALS = {
    "abuse",
    "domainabuse",
    "dns-admin",
    "dnsadmin",
    "hostmaster",
    "postmaster",
    "webmaster",
    "noc",
    "whois",
    "privacy",
    "registration",
}

_WHOIS_NOISE_DOMAINS = {
    "cscglobal.com",
    "godaddy.com",
    "markmonitor.com",
    "networksolutions.com",
    "whoisguard.com",
    "domainsbyproxy.com",
    "privacyprotect.org",
    "withheldforprivacy.com",
}


def _is_noisy_whois_email(email: str) -> bool:
    email = email.lower()
    if "@" not in email:
        return True
    local, domain = email.split("@", 1)
    if local in _WHOIS_NOISE_LOCALS or local.startswith("abuse"):
        return True
    if domain in _WHOIS_NOISE_DOMAINS:
        return True
    return False


def _add(bucket: dict[str, list[str]], value: str, source: str) -> None:
    value = value.lower() if "@" in value else value
    if "@" in value and source.startswith("rdap:") and _is_noisy_whois_email(value):
        return
    sources = bucket.setdefault(value, [])
    if source not in sources:
        sources.append(source)


def role_email_candidates(domain: str) -> list[tuple[str, str]]:
    domain = domain.lower().strip().lstrip("@")
    return [(f"{local}@{domain}", f"role:{local}") for local in ROLE_LOCALS]


async def discover_rdap_whois(domain: str) -> ExtraHit:
    """Pull emails/phones from RDAP (free, no API key)."""
    hit = ExtraHit()
    domain = domain.lower().strip().lstrip("@")
    urls = [
        f"https://rdap.org/domain/{domain}",
        f"https://rdap.verisign.com/com/v1/domain/{domain}",
    ]
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rdap+json, application/json"}
    # No automatic redirects — avoids SSRF via redirect chains
    async with httpx.AsyncClient(
        headers=headers, timeout=12.0, follow_redirects=False
    ) as client:
        for url in urls:
            if not is_safe_http_url(url):
                continue
            try:
                response = await client.get(url)
                if response.status_code >= 400:
                    continue
                text = response.text
                for email in extract_emails_from_html(text):
                    _add(hit.emails, email, f"rdap:{url}")
                for phone in extract_phones_from_html(text):
                    _add(hit.phones, phone, f"rdap:{url}")
                if hit.emails or hit.phones:
                    break
            except httpx.HTTPError as exc:
                hit.warnings.append(f"RDAP lookup failed: {exc}")
    if not hit.emails and not hit.phones:
        hit.warnings.append("RDAP/WHOIS had no public contact emails")
    return hit


async def discover_hunter(
    *,
    domain: str | None,
    full_name: str | None = None,
) -> ExtraHit:
    """Optional Hunter.io domain-search + email-finder."""
    hit = ExtraHit()
    settings = get_settings()
    api_key = settings.hunter_api_key
    if not api_key:
        return hit

    headers = {"User-Agent": USER_AGENT, "Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(headers=headers, timeout=20.0) as client:
        if domain:
            try:
                response = await client.get(
                    "https://api.hunter.io/v2/domain-search",
                    params={"domain": domain, "limit": 20},
                )
                if response.status_code in {401, 403}:
                    response = await client.get(
                        "https://api.hunter.io/v2/domain-search",
                        params={"domain": domain, "api_key": api_key, "limit": 20},
                    )
                if response.status_code < 400:
                    data = response.json().get("data") or {}
                    pattern = data.get("pattern")
                    if pattern:
                        # Hunter pattern like "{first}.{last}"
                        hit.preferred_pattern = _hunter_pattern_to_ours(str(pattern))
                    for row in data.get("emails") or []:
                        email = (row.get("value") or "").lower()
                        if email:
                            _add(hit.emails, email, "hunter:domain-search")
                else:
                    hit.warnings.append(f"Hunter domain-search HTTP {response.status_code}")
            except httpx.HTTPError as exc:
                hit.warnings.append(f"Hunter domain-search error: {exc}")

        if domain and full_name:
            first, last, _ = split_name(full_name)
            if first:
                params: dict[str, str] = {
                    "domain": domain,
                    "first_name": first,
                }
                if last:
                    params["last_name"] = last
                try:
                    response = await client.get(
                        "https://api.hunter.io/v2/email-finder",
                        params=params,
                    )
                    if response.status_code in {401, 403}:
                        params_with_key = {**params, "api_key": api_key}
                        response = await client.get(
                            "https://api.hunter.io/v2/email-finder",
                            params=params_with_key,
                        )
                    if response.status_code < 400:
                        data = response.json().get("data") or {}
                        email = (data.get("email") or "").lower()
                        if email:
                            _add(hit.emails, email, "hunter:email-finder")
                    elif response.status_code != 404:
                        hit.warnings.append(f"Hunter email-finder HTTP {response.status_code}")
                except httpx.HTTPError as exc:
                    hit.warnings.append(f"Hunter email-finder error: {exc}")

    return hit


def _hunter_pattern_to_ours(pattern: str) -> str | None:
    mapping = {
        "{first}.{last}": "first.last",
        "{first}{last}": "firstlast",
        "{f}{last}": "flast",
        "{first}_{last}": "first_last",
        "{first}-{last}": "first-last",
        "{first}": "first",
        "{last}": "last",
        "{last}.{first}": "last.first",
        "{f}.{last}": "f.last",
        "{first}.{l}": "first.l",
    }
    return mapping.get(pattern.lower().strip())


async def discover_sitemap_and_pdfs(
    seed_url: str,
    *,
    domain: str | None,
    max_urls: int = 6,
) -> ExtraHit:
    """Parse sitemap.xml and lightly extract emails from listed HTML/PDF URLs."""
    hit = ExtraHit()
    if not seed_url:
        return hit
    from urllib.parse import urlparse, urljoin

    parsed = urlparse(seed_url if "://" in seed_url else f"https://{seed_url}")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    sitemap_urls = [f"{origin}/sitemap.xml", f"{origin}/sitemap_index.xml"]

    headers = {"User-Agent": USER_AGENT}
    found_links: list[str] = []

    async with httpx.AsyncClient(headers=headers, timeout=15.0) as client:
        for sm_url in sitemap_urls:
            if not is_safe_http_url(sm_url):
                continue
            try:
                response = await safe_get(client, sm_url)
                if response.status_code >= 400:
                    continue
                text = response.text
                locs = re.findall(r"<loc>\s*([^<]+)\s*</loc>", text, flags=re.I)
                for loc in locs:
                    loc = loc.strip()
                    lower = loc.lower()
                    if any(
                        k in lower
                        for k in (
                            "contact",
                            "about",
                            "team",
                            "people",
                            "press",
                            "media",
                            "career",
                            ".pdf",
                        )
                    ):
                        found_links.append(loc)
                if found_links:
                    break
            except httpx.HTTPError:
                continue

        # Also try common PDF/press paths
        for path in ("/press", "/newsroom", "/media", "/about/contact"):
            found_links.append(urljoin(origin + "/", path.lstrip("/")))

        uniq: list[str] = []
        seen: set[str] = set()
        for link in found_links:
            key = link.rstrip("/").lower()
            if key in seen or not is_safe_http_url(link):
                continue
            seen.add(key)
            uniq.append(link)

        for link in uniq[:max_urls]:
            try:
                response = await safe_get(client, link)
                if response.status_code >= 400:
                    continue
                ctype = response.headers.get("content-type", "").lower()
                body = response.content
                text = ""
                if "pdf" in ctype or link.lower().endswith(".pdf"):
                    text = _extract_pdf_text(body)
                    source_type = f"sitemap-pdf:{link}"
                else:
                    text = response.text
                    source_type = f"sitemap:{link}"
                for email in extract_emails_from_html(text):
                    if domain and not email_matches_domain(email, domain):
                        # keep off-domain but still record
                        pass
                    _add(hit.emails, email, source_type)
                for phone in extract_phones_from_html(text):
                    _add(hit.phones, phone, source_type)
            except httpx.HTTPError:
                continue

    if not hit.emails:
        hit.warnings.append("Sitemap/PDF pass found no emails")
    return hit


def _extract_pdf_text(data: bytes) -> str:
    """Best-effort PDF text extraction without requiring a heavy dependency."""
    try:
        from pypdf import PdfReader  # type: ignore
        import io

        reader = PdfReader(io.BytesIO(data))
        chunks: list[str] = []
        for page in reader.pages[:8]:
            chunks.append(page.extract_text() or "")
        return "\n".join(chunks)
    except Exception:
        # Fallback: raw latin-1 scan for mailto-like strings
        try:
            return data.decode("latin-1", errors="ignore")
        except Exception:
            return ""
