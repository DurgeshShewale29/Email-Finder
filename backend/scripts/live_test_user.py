from __future__ import annotations

import sys

import httpx

BASE = "http://127.0.0.1:8004"


def show(label: str, data: dict) -> None:
    print("=" * 60)
    print(label)
    print("domain:", data.get("resolved_domain"))
    print("person:", data.get("person_name"))
    print("company:", data.get("company_name"))
    print("source:", data.get("source_kind"))
    print("backend:", data.get("verification_backend"))
    print("summary:", data.get("summary"))
    print("pages:", len(data.get("pages_scanned") or []))
    print("warnings:")
    for w in (data.get("warnings") or [])[:10]:
        print(" *", w)
    print("emails:")
    for e in (data.get("emails") or [])[:15]:
        print(
            " -",
            e.get("value"),
            "|",
            e.get("status"),
            "|",
            f"{e.get('confidence')}%",
            "|",
            e.get("source_types"),
            "|",
            e.get("pattern"),
        )
    print("phones:")
    for p in (data.get("phones") or [])[:5]:
        print(" -", p.get("value"), "|", f"{p.get('confidence')}%", "|", p.get("source_types"))


def main() -> int:
    client = httpx.Client(timeout=240.0)
    health = client.get(f"{BASE}/api/health")
    print("HEALTH", health.status_code, health.json())

    tests = [
        (
            "TEST 1: Finastra website + name (verify ON)",
            {
                "url": "https://www.finastra.com/",
                "full_name": "Durgesh Shewale",
                "company_domain": "finastra.com",
                "company_name": "Finastra",
                "max_pages": 8,
                "verify_smtp": True,
                "public_search": True,
            },
        ),
        (
            "TEST 2: LinkedIn + Finastra domain (verify ON)",
            {
                "url": "https://www.linkedin.com/in/durgesh-shewale-/",
                "full_name": "Durgesh Shewale",
                "company_domain": "finastra.com",
                "company_name": "Finastra",
                "max_pages": 4,
                "verify_smtp": True,
                "public_search": True,
            },
        ),
        (
            "TEST 3: Instagram + Finastra domain (verify ON)",
            {
                "url": "https://www.instagram.com/durgesh_shewale_29/",
                "full_name": "Durgesh Shewale",
                "company_domain": "finastra.com",
                "max_pages": 3,
                "verify_smtp": True,
                "public_search": False,
            },
        ),
    ]

    for label, payload in tests:
        resp = client.post(f"{BASE}/api/find", json=payload)
        print("HTTP", resp.status_code, label)
        if resp.status_code != 200:
            print(resp.text[:1000])
            continue
        show(label, resp.json())

    return 0


if __name__ == "__main__":
    sys.exit(main())
