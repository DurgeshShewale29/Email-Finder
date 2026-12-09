from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
import tldextract

from app.services.extractors import (
    extract_emails_from_html,
    extract_links,
    extract_phones_from_html,
    prioritize_contact_urls,
)
from app.services.net_safety import is_safe_http_url, safe_get

USER_AGENT = (
    "Mozilla/5.0 (compatible; EmailFinderBot/1.0; +https://localhost; research)"
)

CONTACT_PATHS = (
    "/contact",
    "/contact-us",
    "/contactus",
    "/about",
    "/about-us",
    "/about/contact",
    "/team",
    "/people",
    "/company",
    "/support",
    "/help",
    "/impressum",
    "/press",
    "/media",
    "/newsroom",
    "/careers",
    "/investors",
    "/legal",
    "/privacy",
)


@dataclass
class PageResult:
    url: str
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    title: str | None = None
    error: str | None = None


@dataclass
class CrawlResult:
    seed: str
    domain: str | None
    pages: list[PageResult] = field(default_factory=list)
    emails: dict[str, list[str]] = field(default_factory=dict)  # email -> sources
    phones: dict[str, list[str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return url
    if not urlparse(url).scheme:
        url = "https://" + url
    return url.rstrip("/")


def registrable_domain(url_or_host: str) -> str | None:
    value = url_or_host.strip()
    if "://" not in value:
        value = "https://" + value
    host = urlparse(value).hostname or ""
    ext = tldextract.extract(host)
    if not ext.domain or not ext.suffix:
        return host.lower() or None
    return f"{ext.domain}.{ext.suffix}".lower()


async def fetch_page(client: httpx.AsyncClient, url: str) -> PageResult:
    try:
        if not is_safe_http_url(url):
            return PageResult(url=url, error="Blocked unsafe URL")
        response = await safe_get(client, url)
        content_type = response.headers.get("content-type", "")
        if "text/html" not in content_type and "text/plain" not in content_type:
            return PageResult(url=str(response.url), error="Non-HTML response")
        html = response.text
        emails = extract_emails_from_html(html, str(response.url))
        phones = extract_phones_from_html(html)
        links = extract_links(html, str(response.url))
        title = None
        lower = html.lower()
        if "<title" in lower:
            start = lower.find("<title")
            start = lower.find(">", start) + 1
            end = lower.find("</title>", start)
            if start > 0 and end > start:
                title = html[start:end].strip()
        return PageResult(
            url=str(response.url),
            emails=emails,
            phones=phones,
            links=links,
            title=title,
        )
    except httpx.HTTPError as exc:
        return PageResult(url=url, error=str(exc))


async def crawl_website(seed_url: str, max_pages: int = 8) -> CrawlResult:
    seed = normalize_url(seed_url)
    domain = registrable_domain(seed)
    result = CrawlResult(seed=seed, domain=domain)

    if not domain:
        result.warnings.append("Could not resolve registrable domain")
        return result
    if not is_safe_http_url(seed):
        result.warnings.append("Blocked unsafe seed URL")
        return result

    parsed = urlparse(seed)
    origin = f"{parsed.scheme}://{parsed.netloc}"

    queue: list[str] = [seed]
    for path in CONTACT_PATHS:
        queue.append(origin + path)
    queue = list(dict.fromkeys(queue))

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
    }

    visited: set[str] = set()
    async with httpx.AsyncClient(headers=headers, timeout=15.0) as client:
        while queue and len(visited) < max_pages:
            batch = []
            while queue and len(batch) < 3 and len(visited) + len(batch) < max_pages:
                next_url = queue.pop(0)
                key = next_url.rstrip("/").lower()
                if key in visited:
                    continue
                visited.add(key)
                batch.append(next_url)

            if not batch:
                break

            pages = await asyncio.gather(*(fetch_page(client, u) for u in batch))
            for page in pages:
                result.pages.append(page)
                if page.error:
                    result.warnings.append(f"{page.url}: {page.error}")
                    continue
                for email in page.emails:
                    result.emails.setdefault(email, []).append(page.url)
                for phone in page.phones:
                    result.phones.setdefault(phone, []).append(page.url)

                prioritized = prioritize_contact_urls(page.links, seed)
                for link in prioritized:
                    if not is_safe_http_url(link):
                        continue
                    key = link.rstrip("/").lower()
                    if key not in visited and link not in queue:
                        queue.append(link)

    return result
