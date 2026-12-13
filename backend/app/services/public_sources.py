from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import get_settings
from app.services.crawler import normalize_url, registrable_domain
from app.services.extractors import extract_emails_from_html, extract_phones_from_html
from app.services.net_safety import is_safe_http_url, safe_get

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


@dataclass
class PublicHit:
    emails: dict[str, list[str]] = field(default_factory=dict)
    phones: dict[str, list[str]] = field(default_factory=dict)
    pages: list[str] = field(default_factory=list)
    suggested_domain: str | None = None
    warnings: list[str] = field(default_factory=list)


def _add_email(bucket: dict[str, list[str]], email: str, source: str) -> None:
    email = email.lower()
    sources = bucket.setdefault(email, [])
    if source not in sources:
        sources.append(source)


def _add_phone(bucket: dict[str, list[str]], phone: str, source: str) -> None:
    sources = bucket.setdefault(phone, [])
    if source not in sources:
        sources.append(source)


def _unwrap_ddg_link(href: str) -> str | None:
    if not href:
        return None
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in (parsed.netloc or "") and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        if "uddg" in qs:
            return unquote(qs["uddg"][0])
    if parsed.scheme in {"http", "https"}:
        return href
    return None


async def suggest_company_domain(company_or_query: str) -> str | None:
    """Resolve likely company domain via Clearbit autocomplete (no API key)."""
    query = (company_or_query or "").strip()
    if not query:
        return None
    # Already a domain?
    if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", query.lower()):
        return query.lower().lstrip("@")

    headers = {"User-Agent": USER_AGENT}
    try:
        async with httpx.AsyncClient(headers=headers, timeout=10.0) as client:
            response = await client.get(
                "https://autocomplete.clearbit.com/v1/companies/suggest",
                params={"query": query},
            )
            if response.status_code >= 400:
                return None
            data = response.json()
            if isinstance(data, list) and data:
                domain = data[0].get("domain")
                if domain:
                    return str(domain).lower()
    except httpx.HTTPError:
        return None
    return None


async def _ddg_search(client: httpx.AsyncClient, query: str) -> list[tuple[str, str]]:
    """Return list of (url, snippet) from DuckDuckGo HTML."""
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    try:
        response = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        if response.status_code >= 400:
            # GET fallback
            response = await client.get(url)
        html = response.text
    except httpx.HTTPError:
        return []

    soup = BeautifulSoup(html, "lxml")
    results: list[tuple[str, str]] = []
    for result in soup.select(".result"):
        anchor = result.select_one("a.result__a")
        snippet_el = result.select_one(".result__snippet")
        if not anchor or not anchor.get("href"):
            continue
        link = _unwrap_ddg_link(anchor["href"])
        if not link:
            continue
        snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
        results.append((link, snippet))
    return results


async def _fetch_and_extract(
    client: httpx.AsyncClient, url: str
) -> tuple[list[str], list[str]]:
    try:
        if not is_safe_http_url(url):
            return [], []
        response = await safe_get(client, url)
        if response.status_code >= 400:
            return [], []
        ctype = response.headers.get("content-type", "")
        if "text/html" not in ctype and "text/plain" not in ctype:
            return [], []
        html = response.text
        return extract_emails_from_html(html, url), extract_phones_from_html(html)
    except httpx.HTTPError:
        return [], []


async def discover_public_contacts(
    *,
    domain: str | None,
    person_name: str | None = None,
    company_name: str | None = None,
) -> PublicHit:
    settings = get_settings()
    hit = PublicHit()
    if not settings.public_search_enabled:
        hit.warnings.append("Public search disabled")
        return hit

    queries: list[str] = []
    # Person@company queries first — otherwise domain-only queries fill the cap
    # and named-person discovery never runs.
    if domain and person_name:
        first = person_name.strip().split()[0] if person_name.strip() else ""
        last = (
            person_name.strip().split()[-1]
            if len(person_name.strip().split()) >= 2
            else ""
        )
        queries.extend(
            [
                f'"{person_name}" "@{domain}"',
                f'"{person_name}" {domain} (email OR contact OR mailto)',
                f'"{person_name}" site:{domain}',
                f'"{person_name}" "{domain}" email',
                f'"{person_name}" filetype:pdf "@{domain}"',
                f'site:github.com "{person_name}" "@{domain}"',
            ]
        )
        if first and last:
            queries.extend(
                [
                    f'"{first}.{last}@{domain}"',
                    f'"{first}{last}@{domain}"',
                    f'"{first[0]}{last}@{domain}"',
                    f'"{person_name}" "{first}.{last}@"',
                ]
            )
    if domain:
        queries.extend(
            [
                f'"@{domain}"',
                f'site:{domain} "@{domain}"',
                f'site:{domain} (email OR contact OR mailto)',
                f'"@{domain}" (press OR media OR careers OR contact)',
                f'site:github.com "@{domain}"',
                f'filetype:pdf "@{domain}"',
                f'contact email "@{domain}"',
            ]
        )
        if company_name and not person_name:
            queries.append(f'"{company_name}" "@{domain}" email')
    elif person_name and company_name:
        queries.extend(
            [
                f'"{person_name}" "{company_name}" email',
                f'"{person_name}" "{company_name}" contact',
                f'"{person_name}" "{company_name}" "@"',
            ]
        )
    elif company_name:
        queries.append(f'"{company_name}" contact email')

    if not queries:
        return hit

    # Deeper when we have a named person to find
    query_cap = 14 if person_name else 8
    page_cap = (
        max(settings.public_search_max_results, 16)
        if person_name
        else settings.public_search_max_results
    )

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
    }

    async with httpx.AsyncClient(headers=headers, timeout=15.0) as client:
        # Suggest domain if missing — then prepend person@domain queries
        if not domain and company_name:
            suggested = await suggest_company_domain(company_name)
            if suggested:
                hit.suggested_domain = suggested
                domain = suggested
                extra: list[str] = []
                if person_name:
                    extra.extend(
                        [
                            f'"{person_name}" "@{domain}"',
                            f'"{person_name}" {domain} (email OR contact)',
                            f'"{person_name}" site:{domain}',
                        ]
                    )
                extra.append(f'"@{domain}"')
                queries = extra + queries

        search_jobs = [_ddg_search(client, q) for q in queries[:query_cap]]
        search_results = await asyncio.gather(*search_jobs)

        seen_urls: set[str] = set()
        ranked_urls: list[str] = []
        for batch in search_results:
            for link, snippet in batch:
                source = f"search:{link}"
                # Snippet emails
                for email in extract_emails_from_html(snippet):
                    _add_email(hit.emails, email, source)
                for phone in extract_phones_from_html(snippet):
                    _add_phone(hit.phones, phone, source)

                if not is_safe_http_url(link):
                    continue
                key = normalize_url(link).lower()
                if key in seen_urls:
                    continue
                # Prefer same-domain pages
                link_domain = registrable_domain(link)
                if domain and link_domain == domain:
                    ranked_urls.insert(0, link)
                else:
                    ranked_urls.append(link)
                seen_urls.add(key)

        # Prefer pages that mention the person in the URL/path when possible
        if person_name:
            tokens = [
                t.lower()
                for t in re.split(r"\W+", person_name)
                if len(t) >= 3
            ]

            def _person_rank(u: str) -> int:
                low = u.lower()
                return sum(1 for t in tokens if t in low)

            ranked_urls.sort(
                key=lambda u: (
                    0 if domain and registrable_domain(u) == domain else 1,
                    -_person_rank(u),
                )
            )

        fetch_urls = ranked_urls[:page_cap]
        pages = await asyncio.gather(*(_fetch_and_extract(client, u) for u in fetch_urls))
        for url, (emails, phones) in zip(fetch_urls, pages, strict=False):
            hit.pages.append(url)
            for email in emails:
                _add_email(hit.emails, email, url)
            for phone in phones:
                _add_phone(hit.phones, phone, url)

    if not hit.emails and not hit.phones:
        hit.warnings.append("Public web search found no additional contacts")
    return hit
