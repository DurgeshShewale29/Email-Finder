from __future__ import annotations

import re
from urllib.parse import unquote, urljoin, urlparse

import phonenumbers
from bs4 import BeautifulSoup

EMAIL_RE = re.compile(
    r"(?i)\b([a-z0-9](?:[a-z0-9._%+\-]{0,62}[a-z0-9])?)@(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\b"
)

# Only match explicit obfuscation tokens — never the letters "at" inside words
# e.g. name [at] domain [dot] com  |  name (at) domain (dot) com  |  name at domain dot com
OBFUSCATED_RE = re.compile(
    r"(?i)\b([a-z0-9._%+\-]{1,64})\s*"
    r"(?:\(\s*at\s*\)|\[\s*at\s*\]|(?<![a-z0-9])at(?![a-z0-9])|@)\s*"
    r"([a-z0-9\-]+(?:\s*[\[\(\.]?\s*dot\s*[\]\)]?\s*[a-z0-9\-]+|\.[a-z0-9\-]+)+)"
)

COMMON_TLDS = {
    "com",
    "org",
    "net",
    "io",
    "co",
    "ai",
    "app",
    "dev",
    "info",
    "biz",
    "edu",
    "gov",
    "us",
    "uk",
    "ca",
    "au",
    "de",
    "fr",
    "in",
    "eu",
    "me",
    "tv",
    "cc",
    "xyz",
    "tech",
    "online",
    "store",
    "shop",
    "cloud",
    "email",
}

PHONE_CANDIDATE_RE = re.compile(
    r"(?:\+?\d[\d\s().\-]{7,}\d)"
)

NOISE_EMAIL_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".css",
    ".js",
)

ROLE_LOCAL_PARTS = {
    "info",
    "contact",
    "hello",
    "support",
    "sales",
    "marketing",
    "hr",
    "humanresources",
    "people",
    "peopleops",
    "talent",
    "recruiting",
    "ceo",
    "chief",
    "executive",
    "founder",
    "cofounder",
    "careers",
    "press",
    "media",
    "admin",
    "office",
    "team",
    "enquiries",
    "inquiry",
    "help",
}


def _looks_like_domain(domain: str) -> bool:
    parts = domain.lower().split(".")
    if len(parts) < 2:
        return False
    tld = parts[-1]
    if tld in COMMON_TLDS:
        return True
    # Allow multi-part country TLDs like co.uk, com.au
    if len(parts) >= 3 and parts[-1] in {"uk", "au", "nz", "za", "br", "jp", "kr", "in"}:
        return True
    # Unknown but plausible TLD (2–6 alpha)
    return bool(re.fullmatch(r"[a-z]{2,6}", tld))


def _clean_email(raw: str) -> str | None:
    email = raw.strip().lower().rstrip(".,;:)>\"'")
    email = re.sub(r"\s+", "", email)
    email = email.replace("[dot]", ".").replace("(dot)", ".")
    while ".." in email:
        email = email.replace("..", ".")
    if any(email.endswith(sfx) for sfx in NOISE_EMAIL_SUFFIXES):
        return None
    if email.count("@") != 1:
        return None
    local, domain = email.split("@", 1)
    if not local or not domain or "." not in domain:
        return None
    if len(email) > 254 or len(local) > 64:
        return None
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return None
    if not _looks_like_domain(domain):
        return None
    # Reject very short junk locals from HTML artifacts
    if len(local) == 1 and local.isalpha():
        return None
    return email


def extract_emails_from_text(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    for match in EMAIL_RE.finditer(text or ""):
        email = _clean_email(match.group(0))
        if email and email not in seen:
            seen.add(email)
            found.append(email)

    for match in OBFUSCATED_RE.finditer(text or ""):
        local = match.group(1)
        domain_raw = match.group(2)
        domain = re.sub(
            r"\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\bdot\b)\s*",
            ".",
            domain_raw,
            flags=re.I,
        )
        domain = re.sub(r"\s+", "", domain)
        email = _clean_email(f"{local}@{domain}")
        if email and email not in seen:
            seen.add(email)
            found.append(email)

    return found


def extract_emails_from_html(html: str, base_url: str | None = None) -> list[str]:
    soup = BeautifulSoup(html or "", "lxml")
    found: list[str] = []
    seen: set[str] = set()

    def add(value: str | None) -> None:
        if not value:
            return
        email = _clean_email(value)
        if email and email not in seen:
            seen.add(email)
            found.append(email)

    for a in soup.select('a[href^="mailto:"]'):
        href = a.get("href", "")
        mail = href.split(":", 1)[-1].split("?", 1)[0]
        add(unquote(mail))

    # Remove scripts/styles noise for text pass
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    text = soup.get_text(" ", strip=True)
    for email in extract_emails_from_text(text):
        add(email)

    # Also scan raw HTML for mailto / JSON embeds
    for email in extract_emails_from_text(html or ""):
        add(email)

    _ = base_url  # reserved for future absolute mailto resolution
    return found


def extract_phones_from_text(text: str, default_region: str = "US") -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    for match in PHONE_CANDIDATE_RE.finditer(text or ""):
        candidate = match.group(0)
        try:
            parsed = phonenumbers.parse(candidate, default_region)
            if not phonenumbers.is_possible_number(parsed):
                continue
            if not phonenumbers.is_valid_number(parsed):
                # Keep possible international numbers that fail strict region checks
                if not candidate.strip().startswith("+"):
                    continue
            e164 = phonenumbers.format_number(
                parsed, phonenumbers.PhoneNumberFormat.E164
            )
            if e164 not in seen:
                seen.add(e164)
                found.append(e164)
        except phonenumbers.NumberParseException:
            continue

    return found


def extract_phones_from_html(html: str, default_region: str = "US") -> list[str]:
    soup = BeautifulSoup(html or "", "lxml")
    found: list[str] = []
    seen: set[str] = set()

    def add_many(values: list[str]) -> None:
        for value in values:
            if value not in seen:
                seen.add(value)
                found.append(value)

    for a in soup.select('a[href^="tel:"]'):
        href = a.get("href", "")
        number = unquote(href.split(":", 1)[-1])
        add_many(extract_phones_from_text(number, default_region))

    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    add_many(extract_phones_from_text(soup.get_text(" ", strip=True), default_region))
    return found


def extract_links(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html or "", "lxml")
    links: list[str] = []
    seen: set[str] = set()
    base_host = urlparse(base_url).netloc.lower()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https"):
            continue
        if parsed.netloc.lower() != base_host:
            continue
        clean = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if clean not in seen:
            seen.add(clean)
            links.append(clean)

    return links


def prioritize_contact_urls(urls: list[str], seed: str) -> list[str]:
    keywords = (
        "contact",
        "about",
        "team",
        "people",
        "support",
        "help",
        "company",
        "impressum",
        "legal",
        "careers",
        "press",
    )

    def score(url: str) -> tuple[int, int]:
        path = urlparse(url).path.lower()
        hit = any(k in path for k in keywords)
        return (0 if hit else 1, len(path))

    unique = []
    seen = {seed.rstrip("/")}
    for url in urls:
        key = url.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        unique.append(url)

    return sorted(unique, key=score)


def is_role_email(email: str) -> bool:
    local = email.split("@", 1)[0].lower()
    base = local.split("+", 1)[0]
    return base in ROLE_LOCAL_PARTS
