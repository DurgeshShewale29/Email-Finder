from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.config import get_settings
from app.models.schemas import VerificationStatus


@dataclass
class ApiVerifyResult:
    status: VerificationStatus
    confidence: float
    is_catch_all: bool | None = None
    provider: str | None = None
    notes: list[str] | None = None


def api_verifier_configured() -> bool:
    settings = get_settings()
    return bool(
        settings.email_verifier_provider != "none" and settings.email_verifier_api_key
    )


def _map_emailable(state: str, reason: str | None, score: float | None) -> ApiVerifyResult:
    notes = [f"Emailable state={state}"]
    if reason:
        notes.append(f"Emailable reason={reason}")
    conf = float(score) if score is not None else 70.0

    state_l = (state or "").lower()
    if state_l == "deliverable":
        return ApiVerifyResult(VerificationStatus.VALID, max(conf, 90.0), False, "emailable", notes)
    if state_l == "undeliverable":
        return ApiVerifyResult(VerificationStatus.INVALID, min(conf, 15.0), False, "emailable", notes)
    if state_l in {"risky", "unknown"}:
        # catch-all / accept-all often lands here
        if reason and "accept" in reason.lower():
            return ApiVerifyResult(
                VerificationStatus.CATCH_ALL, min(max(conf, 50.0), 65.0), True, "emailable", notes
            )
        status = (
            VerificationStatus.RISKY if state_l == "risky" else VerificationStatus.UNKNOWN
        )
        return ApiVerifyResult(status, conf, None, "emailable", notes)
    return ApiVerifyResult(VerificationStatus.UNKNOWN, conf, None, "emailable", notes)


def _map_abstract(payload: dict) -> ApiVerifyResult:
    deliverability = str(payload.get("deliverability") or "").lower()
    is_valid_format = bool((payload.get("is_valid_format") or {}).get("value", True))
    is_mx = bool((payload.get("is_mx_found") or {}).get("value", False))
    is_smtp = (payload.get("is_smtp_valid") or {}).get("value")
    is_catchall = (payload.get("is_catchall_email") or {}).get("value")
    quality = payload.get("quality_score")
    try:
        conf = float(quality) * 100 if quality is not None else 65.0
    except (TypeError, ValueError):
        conf = 65.0

    notes = [f"Abstract deliverability={deliverability or 'n/a'}"]
    if not is_valid_format:
        return ApiVerifyResult(VerificationStatus.INVALID, 0.0, False, "abstract", notes)
    if not is_mx:
        return ApiVerifyResult(VerificationStatus.INVALID, 5.0, False, "abstract", notes)
    if is_catchall is True:
        return ApiVerifyResult(
            VerificationStatus.CATCH_ALL, min(max(conf, 50.0), 65.0), True, "abstract", notes
        )
    if deliverability == "deliverable" or is_smtp is True:
        return ApiVerifyResult(VerificationStatus.VALID, max(conf, 88.0), False, "abstract", notes)
    if deliverability == "undeliverable" or is_smtp is False:
        return ApiVerifyResult(VerificationStatus.INVALID, min(conf, 15.0), False, "abstract", notes)
    return ApiVerifyResult(VerificationStatus.UNKNOWN, conf, is_catchall, "abstract", notes)


async def verify_via_api(email: str) -> ApiVerifyResult | None:
    settings = get_settings()
    if not api_verifier_configured():
        return None

    provider = settings.email_verifier_provider
    api_key = settings.email_verifier_api_key
    assert api_key is not None

    try:
        # Prefer Authorization header so api_key is less likely to appear in access logs
        async with httpx.AsyncClient(timeout=20.0) as client:
            if provider == "emailable":
                response = await client.get(
                    "https://api.emailable.com/v1/verify",
                    params={"email": email},
                    headers={"Authorization": api_key},
                )
                # Fallback to query param if header-only auth is rejected
                if response.status_code in {401, 403}:
                    response = await client.get(
                        "https://api.emailable.com/v1/verify",
                        params={"email": email, "api_key": api_key},
                    )
                if response.status_code >= 400:
                    return ApiVerifyResult(
                        VerificationStatus.UNKNOWN,
                        40.0,
                        None,
                        "emailable",
                        [f"Emailable HTTP {response.status_code}"],
                    )
                data = response.json()
                return _map_emailable(
                    str(data.get("state") or ""),
                    data.get("reason"),
                    data.get("score"),
                )

            if provider == "abstract":
                response = await client.get(
                    "https://emailvalidation.abstractapi.com/v1/",
                    params={"email": email},
                    headers={"Authorization": api_key},
                )
                if response.status_code in {401, 403}:
                    response = await client.get(
                        "https://emailvalidation.abstractapi.com/v1/",
                        params={"api_key": api_key, "email": email},
                    )
                if response.status_code >= 400:
                    return ApiVerifyResult(
                        VerificationStatus.UNKNOWN,
                        40.0,
                        None,
                        "abstract",
                        [f"Abstract HTTP {response.status_code}"],
                    )
                return _map_abstract(response.json())
    except httpx.HTTPError as exc:
        return ApiVerifyResult(
            VerificationStatus.UNKNOWN,
            35.0,
            None,
            provider,
            [f"Verifier API error: {exc}"],
        )

    return None
