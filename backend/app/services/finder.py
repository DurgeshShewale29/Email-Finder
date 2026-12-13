from __future__ import annotations

from app.config import get_settings
from app.models.schemas import (
    ContactHit,
    FindRequest,
    FindResponse,
    SourceType,
    VerificationStatus,
)
from app.services.api_verifier import api_verifier_configured
from app.services.crawler import crawl_website, normalize_url, registrable_domain
from app.services.extractors import is_role_email
from app.services.net_safety import email_matches_domain, is_company_mail_domain
from app.services.extra_sources import (
    CEO_TITLE_LOCALS,
    HR_TITLE_LOCALS,
    _is_noisy_whois_email,
    ceo_hr_title_candidates,
    discover_hunter,
    discover_rdap_whois,
    discover_sitemap_and_pdfs,
    role_email_candidates,
)
from app.services.patterns import (
    email_matches_person,
    generate_email_candidates,
    infer_domain_pattern,
    prefer_pattern,
)
from app.services.public_sources import discover_public_contacts, suggest_company_domain
from app.services.social import (
    detect_source,
    enrich_social_domain,
    resolve_profile,
    social_guidance,
)
from app.services.verifier import verify_email

_STATUS_RANK = {
    VerificationStatus.VALID: 0,
    VerificationStatus.RISKY: 1,
    VerificationStatus.CATCH_ALL: 2,
    VerificationStatus.UNKNOWN: 3,
    VerificationStatus.INVALID: 4,
}


def _merge_sources(existing: ContactHit, source: str, source_type: SourceType) -> None:
    if source not in existing.sources:
        existing.sources.append(source)
    if source_type not in existing.source_types:
        existing.source_types.append(source_type)


def _title_kind_for_local(local: str) -> str | None:
    base = local.split("+", 1)[0].lower()
    if base in CEO_TITLE_LOCALS:
        return "ceo"
    if base in HR_TITLE_LOCALS:
        return "hr"
    return None


def _classify_email_kind(
    email: str,
    *,
    domain: str | None,
    person_name: str | None,
    source_types: list[SourceType],
    existing_kind: str | None = None,
) -> str:
    if _is_noisy_whois_email(email):
        return "other"
    local = email.split("@", 1)[0]
    # Exact pattern match for the lookup person (not raw substring)
    if person_name and email_matches_person(email, person_name):
        return "personal"
    if existing_kind == "personal":
        return "personal"
    title_kind = _title_kind_for_local(local)
    if title_kind:
        return title_kind
    if existing_kind in {"ceo", "hr"}:
        return existing_kind
    if SourceType.ROLE in source_types or is_role_email(email):
        return "company"
    if SourceType.PATTERN in source_types and person_name:
        # Pattern rows are generated for a named person
        return "personal"
    if SourceType.PATTERN in source_types:
        return "personal"
    if domain and email_matches_domain(email, domain) and person_name:
        return "company"
    if domain and email_matches_domain(email, domain):
        return "company"
    return "other"


async def _verify_with_budget(
    email: str,
    *,
    budget: dict[str, int],
    found_on_page: bool,
    pattern_rank: int | None,
    public_sources: int,
) -> object | None:
    """Run verify_email if under per-request budget; otherwise return None."""
    if budget["used"] >= budget["max"]:
        return None
    budget["used"] += 1
    return await verify_email(
        email,
        check_smtp=True,
        found_on_page=found_on_page,
        pattern_rank=pattern_rank,
        public_sources=public_sources,
    )


async def _add_named_role_patterns(
    *,
    email_map: dict[str, ContactHit],
    full_name: str,
    domain: str,
    kind: str,
    role_label: str,
    preferred: str | None,
    page_emails: set[str],
    public_email_sources: dict[str, int],
    verify_smtp: bool,
    budget: dict[str, int],
    max_pattern_verify: int,
) -> None:
    """Guess ALL person@company patterns for a named CEO/HR contact."""
    candidates = prefer_pattern(generate_email_candidates(full_name, domain), preferred)
    for rank, (email, pattern) in enumerate(candidates):
        note = f"{role_label} candidate for {full_name} at {domain}"
        if email in email_map:
            hit = email_map[email]
            hit.pattern = hit.pattern or pattern
            if SourceType.PATTERN not in hit.source_types:
                hit.source_types.append(SourceType.PATTERN)
            # Upgrade generic kinds. Keep personal sticky — CEO/HR notes still tag
            # the hit so response bucketing can list it under both sections.
            if hit.kind in {"other", "company"}:
                hit.kind = kind  # type: ignore[assignment]
            if note not in hit.notes:
                hit.notes.append(note)
            continue

        found_on_page = email in page_emails
        pub_count = public_email_sources.get(email, 0)
        should_verify = verify_smtp and rank < max_pattern_verify
        verified = None
        if should_verify:
            verified = await _verify_with_budget(
                email,
                budget=budget,
                found_on_page=found_on_page,
                pattern_rank=rank,
                public_sources=pub_count,
            )
        if verified is not None:
            email_map[email] = ContactHit(
                value=verified.email,
                type="email",
                confidence=verified.confidence,
                status=verified.status,
                kind=kind,  # type: ignore[arg-type]
                sources=["pattern-inference"],
                source_types=[SourceType.PATTERN],
                pattern=pattern,
                notes=verified.notes + [note],
            )
        else:
            base = 55.0 - rank * 3.5
            if preferred and pattern == preferred:
                base += 12.0
            if found_on_page:
                base += 20.0
            notes = [note]
            if verify_smtp and (rank >= max_pattern_verify or budget["used"] >= budget["max"]):
                notes.insert(0, "Listed as possible pattern; not mailbox-verified (lower rank)")
            elif not verify_smtp:
                notes.insert(0, "Mailbox verification disabled")
            email_map[email] = ContactHit(
                value=email,
                type="email",
                confidence=max(20.0, base),
                status=VerificationStatus.UNKNOWN,
                kind=kind,  # type: ignore[arg-type]
                sources=["pattern-inference"],
                source_types=[SourceType.PATTERN],
                pattern=pattern,
                notes=notes,
            )


def _upsert_email(
    email_map: dict[str, ContactHit],
    email: str,
    *,
    confidence: float,
    sources: list[str],
    source_type: SourceType,
    notes: list[str] | None = None,
    pattern: str | None = None,
    kind: str | None = None,
) -> None:
    email = email.lower()
    if email in email_map:
        hit = email_map[email]
        hit.confidence = max(hit.confidence, confidence)
        for source in sources:
            _merge_sources(hit, source, source_type)
        if pattern and not hit.pattern:
            hit.pattern = pattern
        if kind:
            # Allow upgrades toward personal; never demote personal to company/ceo
            rank = {"other": 0, "company": 1, "ceo": 2, "hr": 2, "personal": 3}
            if rank.get(kind, 0) >= rank.get(hit.kind, 0):
                hit.kind = kind  # type: ignore[assignment]
        for note in notes or []:
            if note not in hit.notes:
                hit.notes.append(note)
        return

    email_map[email] = ContactHit(
        value=email,
        type="email",
        confidence=confidence,
        kind=kind or "other",  # type: ignore[arg-type]
        sources=list(sources),
        source_types=[source_type],
        pattern=pattern,
        notes=list(notes or []),
    )


def _upsert_phone(
    phone_map: dict[str, ContactHit],
    phone: str,
    *,
    confidence: float,
    sources: list[str],
    source_type: SourceType,
    notes: list[str] | None = None,
    kind: str = "other",
) -> None:
    # Never invent phones — only store numbers extracted from real sources
    if source_type == SourceType.WHOIS:
        return
    if phone in phone_map:
        hit = phone_map[phone]
        hit.confidence = max(hit.confidence, confidence)
        for source in sources:
            _merge_sources(hit, source, source_type)
        for note in notes or []:
            if note not in hit.notes:
                hit.notes.append(note)
        return
    phone_map[phone] = ContactHit(
        value=phone,
        type="phone",
        confidence=confidence,
        kind=kind,  # type: ignore[arg-type]
        sources=list(sources),
        source_types=[source_type],
        notes=list(notes or []),
    )


def _phone_tied_to_person(hit: ContactHit, person_name: str | None) -> bool:
    """Phones are high-risk if wrong — only keep strong person associations."""
    if not person_name:
        return True
    if SourceType.LINKEDIN in hit.source_types or SourceType.INSTAGRAM in hit.source_types:
        return True
    tokens = [t.lower() for t in person_name.split() if len(t) >= 3]
    if not tokens:
        return False
    blob = " ".join(hit.sources + hit.notes).lower()
    # Require the person's name tokens in the source URL/note (not just company site)
    return all(t in blob for t in tokens[:2]) if len(tokens) >= 2 else tokens[0] in blob


def _apply_verification(hit: ContactHit, verified) -> None:
    """Trust verification outcome for status/confidence (never keep inflated crawl scores)."""
    hit.value = verified.email
    hit.status = verified.status
    hit.confidence = verified.confidence
    for note in verified.notes:
        if note not in hit.notes:
            hit.notes.append(note)
    if is_role_email(hit.value) and hit.status == VerificationStatus.VALID:
        hit.status = VerificationStatus.RISKY


def normalize_company_domain(value: str | None) -> str | None:
    """Accept bare domains or full URLs; return mail domain like xoriant.com."""
    if not value or not str(value).strip():
        return None
    raw = str(value).strip().lstrip("@")
    extracted = registrable_domain(raw)
    if extracted:
        return extracted.lower()
    cleaned = raw.lower()
    for prefix in ("https://", "http://"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
    cleaned = cleaned.split("/")[0].split("?")[0].split("#")[0]
    if cleaned.startswith("www."):
        cleaned = cleaned[4:]
    cleaned = cleaned.strip(".")
    return cleaned or None


async def find_contacts(payload: FindRequest) -> FindResponse:
    settings = get_settings()
    url = normalize_url(payload.url) if payload.url and payload.url.strip() else None
    source = detect_source(url) if url else "manual"
    warnings: list[str] = []
    pages_scanned: list[str] = []
    person_name = payload.full_name.strip() if payload.full_name else None
    company_name = payload.company_name.strip() if payload.company_name else None
    raw_domain_input = payload.company_domain.strip() if payload.company_domain else None
    domain = normalize_company_domain(raw_domain_input)
    if raw_domain_input and domain and raw_domain_input.lower().strip() != domain:
        warnings.append(
            f"Normalized company domain from '{raw_domain_input}' to '{domain}'."
        )
    # If user pasted a website URL into the domain field, also crawl it
    if (
        not url
        and raw_domain_input
        and (
            "://" in raw_domain_input
            or raw_domain_input.lower().startswith("www.")
            or "/" in raw_domain_input
        )
    ):
        url = normalize_url(raw_domain_input)
        source = detect_source(url) if url else source
    if domain and not is_company_mail_domain(domain):
        warnings.append(
            f"Provided domain '{domain}' looks like a social/consumer host — results may be wrong."
        )

    email_map: dict[str, ContactHit] = {}
    phone_map: dict[str, ContactHit] = {}
    page_emails: set[str] = set()
    public_email_sources: dict[str, int] = {}

    # --- Social profile path ---
    if source in ("linkedin", "instagram") and url:
        profile = await resolve_profile(url)
        if profile:
            warnings.extend(profile.warnings)
            person_name = person_name or profile.display_name
            # Prefer explicit company_name from request over weak social inference
            company_name = company_name or profile.company_name
            if not domain:
                domain = await enrich_social_domain(profile)

            for tip in social_guidance(
                source,
                has_name=bool(person_name),
                has_domain=bool(domain),
                has_website=bool(profile.website),
            ):
                if tip not in warnings:
                    warnings.append(tip)

            social_type = (
                SourceType.LINKEDIN if source == "linkedin" else SourceType.INSTAGRAM
            )
            for email in profile.emails:
                page_emails.add(email)
                _upsert_email(
                    email_map,
                    email,
                    confidence=72.0,
                    sources=[profile.url],
                    source_type=social_type,
                    notes=["Extracted from public profile HTML/metadata"],
                )
            for phone in profile.phones:
                _upsert_phone(
                    phone_map,
                    phone,
                    confidence=70.0,
                    sources=[profile.url],
                    source_type=social_type,
                    kind="personal",
                    notes=["Extracted from public profile"],
                )

            if profile.website:
                crawl = await crawl_website(profile.website, max_pages=payload.max_pages)
                if crawl.domain and is_company_mail_domain(crawl.domain):
                    domain = domain or crawl.domain
                pages_scanned.extend(p.url for p in crawl.pages if not p.error)
                warnings.extend(crawl.warnings)
                for email, sources in crawl.emails.items():
                    page_emails.add(email)
                    _upsert_email(
                        email_map,
                        email,
                        confidence=82.0,
                        sources=sources,
                        source_type=SourceType.WEBSITE,
                        notes=["Found on linked company website"],
                    )
                for phone, sources in crawl.phones.items():
                    # Company-site phones are not the LinkedIn person — skip on person lookup
                    if person_name:
                        continue
                    _upsert_phone(
                        phone_map,
                        phone,
                        confidence=75.0,
                        sources=sources,
                        source_type=SourceType.WEBSITE,
                        kind="company",
                        notes=["Found on company website"],
                    )

    # --- Website path ---
    elif source == "website" and url:
        crawl = await crawl_website(url, max_pages=payload.max_pages)
        domain = domain or crawl.domain
        pages_scanned.extend(p.url for p in crawl.pages if not p.error)
        warnings.extend(crawl.warnings)
        for email, sources in crawl.emails.items():
            page_emails.add(email)
            _upsert_email(
                email_map,
                email,
                confidence=82.0,
                sources=sources,
                source_type=SourceType.WEBSITE,
                notes=["Found on company website"],
            )
        for phone, sources in crawl.phones.items():
            if person_name:
                continue
            _upsert_phone(
                phone_map,
                phone,
                confidence=78.0,
                sources=sources,
                source_type=SourceType.WEBSITE,
                kind="company",
                notes=["Found on company website"],
            )

    # --- Manual / name+company path ---
    else:
        warnings.append(
            "No website URL provided — using name/company + public search + pattern verification."
        )

    # Resolve domain from company name if still missing
    if not domain and company_name:
        suggested = await suggest_company_domain(company_name)
        if suggested and is_company_mail_domain(suggested):
            domain = suggested
            warnings.append(f"Resolved company domain from company name: {domain}")

    # Never fall back to linkedin.com / Instagram.com as the mail domain
    if url and not domain and source == "website":
        resolved = registrable_domain(url)
        if resolved and is_company_mail_domain(resolved):
            domain = resolved
    elif url and not domain and source in {"linkedin", "instagram"}:
        warnings.append(
            "Could not resolve a company mail domain from the social profile. "
            "Add company domain (e.g. acme.com) for personal email inference."
        )

    preferred_from_hunter: str | None = None

    # --- Public web discovery ---
    if payload.public_search and settings.public_search_enabled:
        public = await discover_public_contacts(
            domain=domain,
            person_name=person_name,
            company_name=company_name,
        )
        warnings.extend(public.warnings)
        if not domain and public.suggested_domain and is_company_mail_domain(
            public.suggested_domain
        ):
            domain = public.suggested_domain
            warnings.append(f"Resolved domain from public search: {domain}")
        pages_scanned.extend(u for u in public.pages if u not in pages_scanned)
        for email, sources in public.emails.items():
            public_email_sources[email] = len(sources)
            same_domain = email_matches_domain(email, domain)
            _upsert_email(
                email_map,
                email,
                confidence=76.0 if same_domain else 62.0,
                sources=sources,
                source_type=SourceType.PUBLIC_SEARCH,
                notes=["Found via public web search"],
            )
        for phone, sources in public.phones.items():
            _upsert_phone(
                phone_map,
                phone,
                confidence=62.0,
                sources=sources,
                source_type=SourceType.PUBLIC_SEARCH,
                notes=["Found via public web search"],
            )

    # --- Extra discovery channels (WHOIS/RDAP, sitemap/PDF, Hunter, role inboxes) ---
    if domain and is_company_mail_domain(domain):
        if settings.whois_lookup:
            whois_hit = await discover_rdap_whois(domain)
            warnings.extend(whois_hit.warnings)
            for email, sources in whois_hit.emails.items():
                _upsert_email(
                    email_map,
                    email,
                    confidence=70.0,
                    sources=sources,
                    source_type=SourceType.WHOIS,
                    notes=["Found via RDAP/WHOIS"],
                )
            # Never add WHOIS/RDAP phones — they are registrar/privacy contacts,
            # not the person or a reliable company direct line.

        if settings.sitemap_scan:
            seed_for_sitemap = url if source == "website" and url else f"https://{domain}"
            sitemap_hit = await discover_sitemap_and_pdfs(
                seed_for_sitemap, domain=domain, max_urls=8
            )
            warnings.extend(sitemap_hit.warnings)
            for email, sources in sitemap_hit.emails.items():
                same_domain = email_matches_domain(email, domain)
                if same_domain:
                    page_emails.add(email)
                _upsert_email(
                    email_map,
                    email,
                    confidence=80.0 if same_domain else 60.0,
                    sources=sources,
                    source_type=SourceType.SITEMAP,
                    notes=["Found via sitemap/PDF/press crawl"],
                )
            for phone, sources in sitemap_hit.phones.items():
                if person_name:
                    continue
                _upsert_phone(
                    phone_map,
                    phone,
                    confidence=70.0,
                    sources=sources,
                    source_type=SourceType.SITEMAP,
                    kind="company",
                    notes=["Found via sitemap/PDF crawl"],
                )

        hunter_hit = await discover_hunter(domain=domain, full_name=person_name)
        warnings.extend(hunter_hit.warnings)
        preferred_from_hunter = hunter_hit.preferred_pattern
        for email, sources in hunter_hit.emails.items():
            same_domain = email_matches_domain(email, domain)
            if same_domain:
                page_emails.add(email)
            kind_hint = (
                "personal"
                if person_name and email_matches_person(email, person_name)
                else None
            )
            _upsert_email(
                email_map,
                email,
                confidence=90.0 if same_domain else 70.0,
                sources=sources,
                source_type=SourceType.HUNTER,
                notes=["Found via Hunter.io"],
                kind=kind_hint,
            )

    # Crawl company site when we have a mail domain but only came via LinkedIn/manual
    if (
        domain
        and is_company_mail_domain(domain)
        and not any(p for p in pages_scanned if domain in p.lower())
    ):
        crawl = await crawl_website(f"https://{domain}", max_pages=min(payload.max_pages, 6))
        pages_scanned.extend(p.url for p in crawl.pages if not p.error)
        warnings.extend(crawl.warnings)
        for email, sources in crawl.emails.items():
            page_emails.add(email)
            kind_hint = (
                "personal"
                if person_name and email_matches_person(email, person_name)
                else None
            )
            _upsert_email(
                email_map,
                email,
                confidence=82.0,
                sources=sources,
                source_type=SourceType.WEBSITE,
                notes=["Found on company website"],
                kind=kind_hint,
            )
        for phone, sources in crawl.phones.items():
            if person_name:
                continue
            _upsert_phone(
                phone_map,
                phone,
                confidence=75.0,
                sources=sources,
                source_type=SourceType.WEBSITE,
                kind="company",
                notes=["Found on company website"],
            )

    ceo_name = payload.ceo_name.strip() if payload.ceo_name else None
    hr_name = payload.hr_name.strip() if payload.hr_name else None

    verify_budget = {
        "used": 0,
        "max": max(1, settings.max_verifications_per_find),
    }
    # Spend most of the budget on the named person, not title inboxes
    max_pattern_verify = max(1, settings.max_pattern_verify)
    if person_name:
        max_pattern_verify = max(max_pattern_verify, 12)

    # --- Pattern generation for personal FIRST, then optional named CEO/HR ---
    preferred: str | None = None
    if domain and is_company_mail_domain(domain):
        known = [e for e in page_emails if email_matches_domain(e, domain)]
        preferred = preferred_from_hunter or infer_domain_pattern(known, domain)

    if person_name and domain and is_company_mail_domain(domain):
        candidates = prefer_pattern(
            generate_email_candidates(person_name, domain), preferred
        )
        # List ALL common patterns; verify top ranks deeply for person@company
        for rank, (email, pattern) in enumerate(candidates):
            personal_note = f"Personal candidate for {person_name} at {domain}"
            if email in email_map:
                hit = email_map[email]
                hit.pattern = hit.pattern or pattern
                if SourceType.PATTERN not in hit.source_types:
                    hit.source_types.append(SourceType.PATTERN)
                # Always mark as personal when it matches the lookup person
                if hit.kind in {"other", "company", "ceo", "hr"}:
                    hit.kind = "personal"  # type: ignore[assignment]
                elif hit.kind != "personal":
                    hit.kind = "personal"  # type: ignore[assignment]
                if personal_note not in hit.notes:
                    hit.notes.append(personal_note)
                # Verify existing discovery hits that were never checked
                if (
                    payload.verify_smtp
                    and hit.status is None
                    and rank < max_pattern_verify
                ):
                    verified = await _verify_with_budget(
                        email,
                        budget=verify_budget,
                        found_on_page=email in page_emails,
                        pattern_rank=rank,
                        public_sources=public_email_sources.get(email, 0),
                    )
                    if verified is not None:
                        _apply_verification(hit, verified)
                        hit.kind = "personal"  # type: ignore[assignment]
                continue

            found_on_page = email in page_emails
            pub_count = public_email_sources.get(email, 0)
            should_verify = payload.verify_smtp and rank < max_pattern_verify
            verified = None
            if should_verify:
                verified = await _verify_with_budget(
                    email,
                    budget=verify_budget,
                    found_on_page=found_on_page,
                    pattern_rank=rank,
                    public_sources=pub_count,
                )
            if verified is not None:
                hit = ContactHit(
                    value=verified.email,
                    type="email",
                    confidence=verified.confidence,
                    status=verified.status,
                    kind="personal",
                    sources=["pattern-inference"],
                    source_types=[SourceType.PATTERN],
                    pattern=pattern,
                    notes=verified.notes + [personal_note],
                )
            else:
                base = 58.0 - rank * 3.5
                if preferred and pattern == preferred:
                    base += 12.0
                if found_on_page:
                    base += 20.0
                notes = [personal_note]
                if payload.verify_smtp and (
                    rank >= max_pattern_verify
                    or verify_budget["used"] >= verify_budget["max"]
                ):
                    notes.insert(
                        0,
                        "Listed as possible pattern; not mailbox-verified (lower rank)",
                    )
                elif not payload.verify_smtp:
                    notes.insert(0, "Mailbox verification disabled")
                hit = ContactHit(
                    value=email,
                    type="email",
                    confidence=max(20.0, base),
                    status=VerificationStatus.UNKNOWN,
                    kind="personal",
                    sources=["pattern-inference"],
                    source_types=[SourceType.PATTERN],
                    pattern=pattern,
                    notes=notes,
                )

            # Keep invalid / unchecked candidates visible (full option list)
            email_map[email] = hit
    elif person_name and domain and not is_company_mail_domain(domain):
        warnings.append(
            f"Skipping pattern generation for non-company domain '{domain}'."
        )
    elif person_name and not domain:
        warnings.append(
            "Person name provided but no company domain resolved — add company domain/name."
        )
    elif source in {"linkedin", "instagram"} and not person_name:
        warnings.append(
            "Could not infer person name from profile. Enter full name for personal email finding."
        )

    if domain and is_company_mail_domain(domain):
        # Named CEO/HR only when the user explicitly provided those fields
        if ceo_name:
            await _add_named_role_patterns(
                email_map=email_map,
                full_name=ceo_name,
                domain=domain,
                kind="ceo",
                role_label="CEO",
                preferred=preferred,
                page_emails=page_emails,
                public_email_sources=public_email_sources,
                verify_smtp=payload.verify_smtp,
                budget=verify_budget,
                max_pattern_verify=min(max_pattern_verify, 6),
            )
        if hr_name:
            await _add_named_role_patterns(
                email_map=email_map,
                full_name=hr_name,
                domain=domain,
                kind="hr",
                role_label="HR",
                preferred=preferred,
                page_emails=page_emails,
                public_email_sources=public_email_sources,
                verify_smtp=payload.verify_smtp,
                budget=verify_budget,
                max_pattern_verify=min(max_pattern_verify, 6),
            )

        # Blind role guesses (ceo@, hr@, info@, talent@, …) only for company-wide
        # lookups. Person@company searches stay focused on the named employee.
        if settings.role_email_probe and not person_name:
            for email, pattern, title_kind in ceo_hr_title_candidates(domain):
                _upsert_email(
                    email_map,
                    email,
                    confidence=52.0,
                    sources=["role-guess"],
                    source_type=SourceType.ROLE,
                    pattern=pattern,
                    kind=title_kind,
                    notes=[
                        f"{title_kind.upper()} title inbox guess "
                        "(not a named person unless matched elsewhere)"
                    ],
                )
            for email, pattern in role_email_candidates(domain):
                if email in email_map:
                    continue
                _upsert_email(
                    email_map,
                    email,
                    confidence=48.0,
                    sources=["role-guess"],
                    source_type=SourceType.ROLE,
                    pattern=pattern,
                    kind="company",
                    notes=["Company role inbox (not a personal employee email)"],
                )

    # --- Verify remaining discovered emails (personal first) ---
    if payload.verify_smtp:
        verify_role_locals = {
            "info",
            "contact",
            "hello",
            "press",
            "media",
            "sales",
            "support",
        } | set(CEO_TITLE_LOCALS) | set(HR_TITLE_LOCALS)

        pending = [
            (email, hit)
            for email, hit in email_map.items()
            if not (
                SourceType.PATTERN in hit.source_types and hit.status is not None
            )
        ]
        # Personal hits first so verification budget isn't eaten by role/company noise
        pending.sort(
            key=lambda item: (
                0
                if item[1].kind == "personal"
                or email_matches_person(item[0], person_name)
                else 1,
                0 if email_matches_domain(item[0], domain or "") else 1,
                -item[1].confidence,
            )
        )

        for email, hit in pending:
            # Person lookup: verify personal (+ pattern matches); skip role/company noise
            if person_name and hit.kind in {"ceo", "hr", "company"}:
                if not email_matches_person(email, person_name):
                    continue
                hit.kind = "personal"  # type: ignore[assignment]
            if SourceType.ROLE in hit.source_types:
                if hit.kind not in {"ceo", "hr"}:
                    local = email.split("@", 1)[0].split("+", 1)[0]
                    if local not in verify_role_locals:
                        continue
            if verify_budget["used"] >= verify_budget["max"]:
                if "Verification budget reached for this request" not in hit.notes:
                    hit.notes.append("Verification budget reached for this request")
                continue
            verified = await _verify_with_budget(
                email,
                budget=verify_budget,
                found_on_page=email in page_emails,
                pattern_rank=None,
                public_sources=public_email_sources.get(email, 0),
            )
            if verified is not None:
                _apply_verification(hit, verified)

    # Classify + drop registrar WHOIS noise from primary results
    for email, hit in list(email_map.items()):
        hit.kind = _classify_email_kind(  # type: ignore[assignment]
            email,
            domain=domain,
            person_name=person_name,
            source_types=hit.source_types,
            existing_kind=hit.kind,
        )
        if hit.kind == "other" and (
            SourceType.WHOIS in hit.source_types or _is_noisy_whois_email(email)
        ):
            del email_map[email]

    def _sort_key(c: ContactHit) -> tuple:
        kind_rank = {"personal": 0, "ceo": 1, "hr": 2, "company": 3, "other": 4}.get(
            c.kind, 5
        )
        return (
            kind_rank,
            _STATUS_RANK.get(c.status or VerificationStatus.UNKNOWN, 9),
            -c.confidence,
            c.value,
        )

    def _note_tagged(hit: ContactHit, prefix: str) -> bool:
        return any(n.startswith(prefix) for n in hit.notes)

    emails = sorted(email_map.values(), key=_sort_key)
    # Allow dual listing when the same address is personal AND a named CEO/HR guess
    personal_emails = [
        e
        for e in emails
        if e.kind == "personal" or _note_tagged(e, "Personal candidate for ")
    ]
    ceo_emails = [
        e for e in emails if e.kind == "ceo" or _note_tagged(e, "CEO candidate for ")
    ]
    hr_emails = [
        e for e in emails if e.kind == "hr" or _note_tagged(e, "HR candidate for ")
    ]
    company_emails = [
        e
        for e in emails
        if e.kind == "company"
        and e not in ceo_emails
        and e not in hr_emails
    ]
    other_emails = [e for e in emails if e.kind == "other"]

    # Phones: never guess; drop WHOIS/registrar noise; for person lookups only keep
    # numbers strongly tied to that person (wrong phone is worse than no phone).
    for phone, hit in list(phone_map.items()):
        if SourceType.WHOIS in hit.source_types and len(hit.source_types) == 1:
            del phone_map[phone]
            continue
        if person_name and not _phone_tied_to_person(hit, person_name):
            del phone_map[phone]
    phones = sorted(phone_map.values(), key=lambda c: (-c.confidence, c.value))
    if person_name and not phones:
        warnings.append(
            "No phone number confidently tied to this person. "
            "We do not guess or show registrar/company switchboard numbers."
        )

    valid_personal = sum(
        1 for e in personal_emails if e.status == VerificationStatus.VALID
    )
    backend = "smtp"
    if api_verifier_configured():
        backend = f"smtp+api:{settings.email_verifier_provider}"

    if person_name and (company_name or domain):
        target = f"{person_name} at {company_name or domain}"
        lookup_target = target
        summary = (
            f"Looking up personal email for {target}. "
            f"Scanned {len(pages_scanned)} page(s). "
            f"Personal: {len(personal_emails)} ({valid_personal} verified-valid). "
            f"CEO: {len(ceo_emails)}. HR: {len(hr_emails)}. "
            f"Other company inboxes: {len(company_emails)}. "
            f"Phones: {len(phones)}."
        )
        checked_personal = [
            e.status for e in personal_emails if e.status is not None
        ]
        if (
            personal_emails
            and checked_personal
            and all(s == VerificationStatus.INVALID for s in checked_personal)
        ):
            warnings.append(
                f"No verified personal mailbox found for {person_name} at {domain}. "
                "Company role inboxes below are general company contacts, not this person."
            )
    else:
        lookup_target = company_name or domain
        summary = (
            f"Scanned {len(pages_scanned)} page(s). "
            f"Found {len(emails)} email candidate(s) "
            f"(CEO: {len(ceo_emails)}, HR: {len(hr_emails)}) "
            f"and {len(phones)} phone number(s)."
        )

    return FindResponse(
        input_url=url,
        resolved_domain=domain,
        person_name=person_name,
        company_name=company_name,
        source_kind=source,
        lookup_target=lookup_target,
        emails=emails,
        personal_emails=personal_emails,
        ceo_emails=ceo_emails,
        hr_emails=hr_emails,
        company_emails=company_emails,
        other_emails=other_emails,
        phones=phones,
        pages_scanned=pages_scanned,
        warnings=warnings,
        summary=summary,
        verification_backend=backend,
    )
