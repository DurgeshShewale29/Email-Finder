from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

BLOCKED_HOSTNAMES = {
    "localhost",
    "metadata",
    "metadata.google.internal",
    "metadata.google.com",
}

# Domains that must never be treated as a company mail domain
NON_COMPANY_DOMAINS = {
    "linkedin.com",
    "instagram.com",
    "facebook.com",
    "fb.com",
    "meta.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "github.com",
    "gitlab.com",
    "bitbucket.org",
    "google.com",
    "gmail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "yahoo.com",
    "duckduckgo.com",
    "bing.com",
    "clearbit.com",
}


def email_domain(email: str) -> str | None:
    if "@" not in (email or ""):
        return None
    return email.rsplit("@", 1)[-1].lower().strip()


def email_matches_domain(email: str, domain: str | None) -> bool:
    """Exact domain match (or subdomain of domain). Avoids endswith('@me.com') false hits."""
    if not domain:
        return False
    ed = email_domain(email)
    d = domain.lower().strip().lstrip("@")
    if not ed or not d:
        return False
    return ed == d or ed.endswith("." + d)


def is_company_mail_domain(domain: str | None) -> bool:
    if not domain:
        return False
    d = domain.lower().strip().lstrip("@")
    if d in NON_COMPANY_DOMAINS:
        return False
    # also block subdomains of non-company roots
    return not any(d == root or d.endswith("." + root) for root in NON_COMPANY_DOMAINS)


def _ip_is_public(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(ip.is_global)


def hostname_resolves_public(hostname: str) -> bool:
    host = (hostname or "").lower().strip().rstrip(".")
    if not host:
        return False
    if host in BLOCKED_HOSTNAMES or host.endswith(".local") or host.endswith(".internal"):
        return False
    # Literal IP in hostname
    try:
        return bool(ipaddress.ip_address(host).is_global)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    if not infos:
        return False
    for info in infos:
        addr = info[4][0]
        if not _ip_is_public(addr):
            return False
    return True


def is_safe_http_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if not parsed.hostname:
        return False
    # Reject credentials in URL
    if parsed.username or parsed.password:
        return False
    return hostname_resolves_public(parsed.hostname)


async def safe_get(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_redirects: int = 5,
) -> httpx.Response:
    """GET with manual redirect following and SSRF checks on each hop."""
    current = url
    for _ in range(max_redirects + 1):
        if not is_safe_http_url(current):
            raise httpx.InvalidURL(f"Blocked unsafe URL: {current}")
        response = await client.get(current, follow_redirects=False)
        if response.is_redirect:
            location = response.headers.get("location")
            if not location:
                return response
            current = urljoin(str(response.url), location)
            continue
        # Final URL may still need a check (DNS rebinding mitigation is best-effort)
        if not is_safe_http_url(str(response.url)):
            raise httpx.InvalidURL(f"Blocked unsafe redirect target: {response.url}")
        return response
    raise httpx.TooManyRedirects("Exceeded redirect limit")
