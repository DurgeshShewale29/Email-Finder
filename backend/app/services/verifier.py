from __future__ import annotations

import asyncio
import random
import smtplib
import socket
import string
from dataclasses import dataclass, field

import dns.asyncresolver
import dns.exception
import dns.resolver
from email_validator import EmailNotValidError, validate_email

from app.config import get_settings
from app.models.schemas import VerificationStatus, VerifyResponse
from app.services.api_verifier import api_verifier_configured, verify_via_api
from app.services.extractors import is_role_email

# Cache domain-level SMTP outcomes to reduce probing
_domain_cache: dict[str, dict] = {}
_smtp_globally_blocked: bool | None = None
_cache_lock = asyncio.Lock()


@dataclass
class SmtpProbeResult:
    accepted: bool | None
    code: int | None = None
    message: str = ""
    notes: list[str] = field(default_factory=list)
    connection_blocked: bool = False


async def check_syntax(email: str) -> tuple[bool, str | None, list[str]]:
    notes: list[str] = []
    try:
        result = validate_email(email, check_deliverability=False)
        normalized = result.normalized
        return True, normalized, notes
    except EmailNotValidError as exc:
        notes.append(f"Syntax invalid: {exc}")
        return False, None, notes


async def resolve_mx(domain: str) -> tuple[list[str], list[str]]:
    notes: list[str] = []
    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 5.0
    try:
        answers = await resolver.resolve(domain, "MX")
        hosts = sorted(
            ((r.preference, str(r.exchange).rstrip(".")) for r in answers),
            key=lambda x: x[0],
        )
        mx_hosts = [h for _, h in hosts if h and h != "."]
        if not mx_hosts:
            notes.append("Null MX — domain does not accept mail")
            return [], notes
        return mx_hosts, notes
    except dns.resolver.NXDOMAIN:
        notes.append("Domain does not exist (NXDOMAIN)")
        return [], notes
    except dns.resolver.NoAnswer:
        try:
            a_answers = await resolver.resolve(domain, "A")
            hosts = [str(r) for r in a_answers]
            notes.append("No MX; falling back to A record")
            return hosts, notes
        except Exception:
            notes.append("No MX or A records")
            return [], notes
    except (dns.exception.DNSException, OSError) as exc:
        notes.append(f"DNS lookup failed: {exc}")
        return [], notes


def _smtp_rcpt(mx_host: str, email: str, timeout: float = 8.0) -> SmtpProbeResult:
    notes: list[str] = []
    host = (mx_host or "").strip().rstrip(".")
    if not host:
        return SmtpProbeResult(None, notes=["Empty MX host"], connection_blocked=True)
    try:
        # Pass host into constructor so STARTTLS has a valid server_hostname/SNI
        with smtplib.SMTP(host=host, port=25, timeout=timeout) as smtp:
            smtp.ehlo_or_helo_if_needed()
            try:
                if smtp.has_extn("starttls"):
                    smtp.starttls()
                    smtp.ehlo_or_helo_if_needed()
            except (smtplib.SMTPException, ValueError, OSError):
                notes.append("STARTTLS failed; continuing without TLS")

            code, message = smtp.mail("verify@email-finder.local")
            if code >= 400:
                return SmtpProbeResult(
                    accepted=None,
                    code=code,
                    message=str(message),
                    notes=notes + ["MAIL FROM rejected"],
                )

            code, message = smtp.rcpt(email)
            msg = message.decode() if isinstance(message, bytes) else str(message)
            if 200 <= code < 300:
                return SmtpProbeResult(True, code, msg, notes)
            if 500 <= code < 600:
                # IP/reputation blocks are not proof the mailbox is invalid
                block_markers = (
                    "spamhaus",
                    "blocked",
                    "blacklist",
                    "block list",
                    "client host",
                    "service unavailable",
                    "not allowed",
                    "access denied",
                    "policy",
                )
                lower = msg.lower()
                if any(m in lower for m in block_markers):
                    notes.append("SMTP block/policy response — treating as inconclusive")
                    return SmtpProbeResult(
                        None, code, msg, notes, connection_blocked=True
                    )
                return SmtpProbeResult(False, code, msg, notes)
            notes.append(f"Temporary SMTP response {code}")
            return SmtpProbeResult(None, code, msg, notes)
    except (socket.timeout, TimeoutError):
        return SmtpProbeResult(None, notes=["SMTP timeout"], connection_blocked=True)
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, OSError) as exc:
        return SmtpProbeResult(
            None,
            notes=[f"SMTP connection error: {exc}"],
            connection_blocked=True,
        )
    except (smtplib.SMTPException, ValueError) as exc:
        return SmtpProbeResult(None, notes=[f"SMTP error: {exc}"], connection_blocked=True)


async def probe_mailbox(email: str, mx_hosts: list[str]) -> SmtpProbeResult:
    global _smtp_globally_blocked
    async with _cache_lock:
        blocked = _smtp_globally_blocked
    if blocked:
        return SmtpProbeResult(
            None,
            notes=["SMTP skipped — outbound port 25 appears blocked on this network"],
            connection_blocked=True,
        )

    settings = get_settings()
    loop = asyncio.get_running_loop()
    last = SmtpProbeResult(None, notes=["No MX hosts"])
    blocked_hits = 0
    for host in mx_hosts[:3]:
        last = await loop.run_in_executor(
            None, _smtp_rcpt, host, email, settings.smtp_timeout_seconds
        )
        if last.connection_blocked:
            blocked_hits += 1
        if last.accepted is not None:
            return last

    if blocked_hits >= min(2, max(1, len(mx_hosts[:3]))):
        async with _cache_lock:
            _smtp_globally_blocked = True
        last.notes.append("Marked SMTP as blocked for this process (will use API fallback)")
        last.connection_blocked = True
    return last


def _random_local(length: int = 16) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "nofound-" + "".join(random.choice(alphabet) for _ in range(length))


async def detect_catch_all(domain: str, mx_hosts: list[str]) -> bool | None:
    async with _cache_lock:
        cached = _domain_cache.get(domain)
        if cached and "is_catch_all" in cached:
            return cached["is_catch_all"]
        if _smtp_globally_blocked:
            return None

    fake = f"{_random_local()}@{domain}"
    result = await probe_mailbox(fake, mx_hosts)
    is_catch_all = result.accepted is True
    if result.accepted is None:
        is_catch_all = None

    if is_catch_all is not None:
        async with _cache_lock:
            _domain_cache.setdefault(domain, {})["is_catch_all"] = is_catch_all
    return is_catch_all


def score_result(
    *,
    syntax_ok: bool,
    has_mx: bool,
    smtp_accepted: bool | None,
    is_catch_all: bool | None,
    found_on_page: bool,
    is_role: bool,
    pattern_rank: int | None = None,
    public_sources: int = 0,
    api_status: VerificationStatus | None = None,
    api_confidence: float | None = None,
) -> tuple[VerificationStatus, float, list[str]]:
    notes: list[str] = []
    if not syntax_ok:
        return VerificationStatus.INVALID, 0.0, ["Invalid syntax"]
    if not has_mx:
        return VerificationStatus.INVALID, 5.0, ["No mail exchangers"]

    confidence = 35.0
    status = VerificationStatus.UNKNOWN

    if found_on_page:
        confidence += 40.0
        notes.append("Found on public page")
    if public_sources > 0:
        confidence += min(12.0 * public_sources, 24.0)
        notes.append(f"Seen in {public_sources} public source(s)")

    if smtp_accepted is True and is_catch_all is False:
        status = VerificationStatus.VALID
        confidence = max(confidence, 92.0)
        notes.append("SMTP accepted and domain is not catch-all")
    elif smtp_accepted is True and is_catch_all is True:
        status = VerificationStatus.CATCH_ALL
        confidence = 55.0 + (25.0 if found_on_page else 0.0)
        notes.append("Domain is catch-all; mailbox not uniquely confirmed")
    elif smtp_accepted is True and is_catch_all is None and api_status is None:
        # Do not treat as confirmed valid — catch-all domains often accept any RCPT
        status = VerificationStatus.UNKNOWN
        confidence = max(confidence, 62.0)
        notes.append(
            "SMTP accepted but catch-all status unknown — not marked valid"
        )
    elif smtp_accepted is False and api_status is None:
        status = VerificationStatus.INVALID
        confidence = 8.0 if not found_on_page else 25.0
        notes.append("SMTP rejected mailbox")
    elif api_status is not None:
        status = api_status
        if api_confidence is not None:
            # For INVALID, do not keep inflated page/search confidence
            if api_status == VerificationStatus.INVALID:
                confidence = min(confidence, api_confidence)
            else:
                confidence = max(confidence, api_confidence)
        notes.append("Used external verification API fallback")
    elif smtp_accepted is False:
        status = VerificationStatus.INVALID
        confidence = 8.0 if not found_on_page else 25.0
        notes.append("SMTP rejected mailbox")
    else:
        status = VerificationStatus.UNKNOWN
        confidence = 45.0 + (30.0 if found_on_page else 0.0)
        notes.append("SMTP inconclusive (greylisting/blocking common)")

    if is_role:
        confidence = min(confidence, 70.0)
        notes.append("Role-based address (info@, sales@, etc.)")
        if status == VerificationStatus.VALID:
            status = VerificationStatus.RISKY

    if pattern_rank is not None and status in (
        VerificationStatus.VALID,
        VerificationStatus.CATCH_ALL,
        VerificationStatus.UNKNOWN,
        VerificationStatus.RISKY,
    ):
        confidence -= min(pattern_rank * 2.5, 15.0)

    if is_catch_all and not found_on_page and smtp_accepted is not False:
        if status != VerificationStatus.INVALID:
            status = VerificationStatus.CATCH_ALL
            confidence = min(confidence, 60.0)

    return status, max(0.0, min(100.0, round(confidence, 1))), notes


async def verify_email(
    email: str,
    *,
    check_smtp: bool = True,
    found_on_page: bool = False,
    pattern_rank: int | None = None,
    public_sources: int = 0,
) -> VerifyResponse:
    settings = get_settings()
    syntax_ok, normalized, notes = await check_syntax(email)
    if not syntax_ok or not normalized:
        return VerifyResponse(
            email=email,
            syntax_ok=False,
            has_mx=False,
            status=VerificationStatus.INVALID,
            confidence=0.0,
            notes=notes,
            verification_method="syntax",
        )

    domain = normalized.split("@", 1)[1]
    mx_hosts, mx_notes = await resolve_mx(domain)
    notes.extend(mx_notes)
    has_mx = bool(mx_hosts)

    smtp_accepted: bool | None = None
    is_catch_all: bool | None = None
    api_status: VerificationStatus | None = None
    api_confidence: float | None = None
    method = "mx"

    if check_smtp and has_mx:
        method = "smtp"
        is_catch_all = await detect_catch_all(domain, mx_hosts)
        probe = await probe_mailbox(normalized, mx_hosts)
        smtp_accepted = probe.accepted
        notes.extend(probe.notes)
        if probe.message:
            notes.append(f"RCPT response: {probe.code} {probe.message}".strip())

        need_api = (
            settings.prefer_api_verifier
            and api_verifier_configured()
            and (
                probe.connection_blocked
                or smtp_accepted is None
                or (smtp_accepted is True and is_catch_all is True)
                or (smtp_accepted is True and is_catch_all is None)
            )
        )
        if need_api:
            api_result = await verify_via_api(normalized)
            if api_result:
                method = f"api:{api_result.provider}"
                api_status = api_result.status
                api_confidence = api_result.confidence
                if api_result.is_catch_all is not None:
                    is_catch_all = api_result.is_catch_all
                notes.extend(api_result.notes or [])
                # Prefer definitive API invalid/valid over inconclusive SMTP
                if api_result.status in {
                    VerificationStatus.VALID,
                    VerificationStatus.INVALID,
                    VerificationStatus.CATCH_ALL,
                    VerificationStatus.RISKY,
                }:
                    smtp_accepted = (
                        True
                        if api_result.status
                        in {
                            VerificationStatus.VALID,
                            VerificationStatus.CATCH_ALL,
                            VerificationStatus.RISKY,
                        }
                        else False
                        if api_result.status == VerificationStatus.INVALID
                        else smtp_accepted
                    )

    elif check_smtp and not has_mx:
        method = "mx"
    elif not check_smtp and api_verifier_configured() and settings.prefer_api_verifier:
        api_result = await verify_via_api(normalized)
        if api_result:
            method = f"api:{api_result.provider}"
            api_status = api_result.status
            api_confidence = api_result.confidence
            is_catch_all = api_result.is_catch_all
            notes.extend(api_result.notes or [])

    status, confidence, score_notes = score_result(
        syntax_ok=True,
        has_mx=has_mx,
        smtp_accepted=smtp_accepted,
        is_catch_all=is_catch_all,
        found_on_page=found_on_page,
        is_role=is_role_email(normalized),
        pattern_rank=pattern_rank,
        public_sources=public_sources,
        api_status=api_status,
        api_confidence=api_confidence,
    )
    notes.extend(score_notes)

    return VerifyResponse(
        email=normalized,
        syntax_ok=True,
        has_mx=has_mx,
        is_catch_all=is_catch_all,
        status=status,
        confidence=confidence,
        mx_hosts=mx_hosts,
        notes=notes,
        verification_method=method,
    )
