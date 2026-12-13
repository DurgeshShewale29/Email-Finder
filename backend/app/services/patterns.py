from __future__ import annotations

import re
import unicodedata


def _slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-zA-Z\s\-']", " ", ascii_only).lower()
    cleaned = cleaned.replace("'", "")
    parts = [p for p in re.split(r"[\s\-]+", cleaned) if p]
    return " ".join(parts)


def split_name(full_name: str) -> tuple[str | None, str | None, list[str]]:
    cleaned = _slug(full_name)
    parts = cleaned.split()
    if not parts:
        return None, None, []
    if len(parts) == 1:
        return parts[0], None, parts
    return parts[0], parts[-1], parts


def generate_email_candidates(full_name: str, domain: str) -> list[tuple[str, str]]:
    """Return (email, pattern_name) ordered by common corporate frequency."""
    first, last, parts = split_name(full_name)
    if not first or not domain:
        return []

    domain = domain.lower().strip().lstrip("@")
    f = first
    fi = first[0]
    candidates: list[tuple[str, str]] = []

    if last:
        l = last
        li = last[0]
        ordered = [
            (f"{f}.{l}@{domain}", "first.last"),
            (f"{f}{l}@{domain}", "firstlast"),
            (f"{fi}{l}@{domain}", "flast"),
            (f"{f}.{li}@{domain}", "first.l"),
            (f"{fi}.{l}@{domain}", "f.last"),
            (f"{f}_{l}@{domain}", "first_last"),
            (f"{f}-{l}@{domain}", "first-last"),
            (f"{l}.{f}@{domain}", "last.first"),
            (f"{l}{fi}@{domain}", "lastf"),
            (f"{l}_{f}@{domain}", "last_first"),
            (f"{fi}_{l}@{domain}", "f_last"),
            (f"{f}@{domain}", "first"),
            (f"{l}@{domain}", "last"),
            (f"{f}{li}@{domain}", "firstl"),
            (f"{l}.{fi}@{domain}", "last.f"),
        ]
    else:
        ordered = [(f"{f}@{domain}", "first")]

    # Middle initial patterns when available
    if last and len(parts) >= 3:
        mi = parts[1][0]
        ordered.insert(2, (f"{f}.{mi}.{last}@{domain}", "first.m.last"))
        ordered.insert(3, (f"{f}{mi}{last}@{domain}", "fmlast"))

    seen: set[str] = set()
    for email, pattern in ordered:
        if email not in seen:
            seen.add(email)
            candidates.append((email, pattern))
    return candidates


def infer_domain_pattern(known_emails: list[str], domain: str) -> str | None:
    """If company emails on domain share a pattern, prefer that pattern."""
    from app.services.net_safety import email_matches_domain

    domain = domain.lower()
    samples = [e for e in known_emails if email_matches_domain(e, domain)]
    if len(samples) < 2:
        return None

    scores: dict[str, int] = {
        "first.last": 0,
        "firstlast": 0,
        "flast": 0,
        "f.last": 0,
        "first": 0,
    }
    for email in samples:
        local = email.split("@", 1)[0]
        if "." in local:
            parts = local.split(".")
            if len(parts) == 2 and len(parts[0]) == 1 and parts[1].isalpha():
                scores["f.last"] += 1
            else:
                scores["first.last"] += 1
        elif local.isalpha() and len(local) <= 2:
            scores["flast"] += 1
        elif local.isalpha() and len(local) > 8:
            scores["firstlast"] += 1
        else:
            scores["first"] += 1

    best = max(scores, key=scores.get)
    if scores[best] >= 2:
        return best
    return None


def prefer_pattern(
    candidates: list[tuple[str, str]], preferred: str | None
) -> list[tuple[str, str]]:
    if not preferred:
        return candidates
    preferred_hits = [c for c in candidates if c[1] == preferred]
    others = [c for c in candidates if c[1] != preferred]
    return preferred_hits + others


def email_matches_person(email: str, person_name: str | None) -> bool:
    """True only if the address matches a generated pattern for that person.

    Avoids false positives from raw substring checks (e.g. \"ed\" in media@,
    or shared last names on unrelated colleagues).
    """
    if not person_name or "@" not in (email or ""):
        return False
    email = email.lower().strip()
    local, domain = email.split("@", 1)
    local = local.split("+", 1)[0]
    if not domain or not local:
        return False
    for candidate, _pattern in generate_email_candidates(person_name, domain):
        if candidate == email or candidate.split("@", 1)[0] == local:
            return True
    return False
