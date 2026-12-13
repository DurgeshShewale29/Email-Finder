# Email Finder

Find **work emails and phone numbers** for a person at a company — from a website, LinkedIn, Instagram, or just a name + domain.

The product does **not** stop at page scraping. It combines discovery, pattern guessing, and mailbox verification, then groups results so a person’s email is never confused with a company inbox.

---

## What it does

| Goal | How |
|------|-----|
| Find **person @ company** | Crawl + public search; if not published, generate common patterns (`first.last@`, `flast@`, …) and verify |
| Guess **CEO / HR** | Title inboxes (`ceo@`, `hr@`, …) plus optional named CEO/HR pattern lists |
| Separate **company roles** | `info@`, `sales@`, `careers@`, etc. listed apart from the person |
| Raise accuracy | MX + SMTP checks, catch-all detection, optional Emailable/Abstract API when SMTP is blocked |

### Result categories

| Section | Meaning |
|---------|---------|
| **Personal** | Candidates for the employee you looked up |
| **CEO** | Leadership title inboxes + named CEO guesses |
| **HR** | HR/talent title inboxes + named HR guesses |
| **Company** | Other role inboxes |
| **Other** | Off-domain / unclassified |
| **Phones** | Numbers found on public pages |

### Verification statuses

| Status | Meaning |
|--------|---------|
| `valid` | Mailbox confirmed and not catch-all |
| `catch_all` | Domain accepts any address |
| `risky` | Likely deliverable but role-based |
| `unknown` | Inconclusive |
| `invalid` | Rejected / no MX / bad syntax |

Invalid and unverified candidates stay visible so you can see what was tried.

---

## Architecture

```mermaid
flowchart TB
  subgraph Clients
    WEB[Web UI<br/>Vite + React]
    EXT[Chrome extension<br/>MV3 popup]
  end

  subgraph API["Backend — FastAPI"]
    MAIN[main.py<br/>CORS · rate limit · auth]
    FIND[finder.py<br/>orchestration]
    MAIN --> FIND
  end

  subgraph Discover["Discovery"]
    CRAWL[crawler + extractors]
    SOCIAL[social LinkedIn / Instagram]
    PUBLIC[public_sources<br/>DuckDuckGo]
    EXTRA[extra_sources<br/>RDAP · sitemap · Hunter · roles]
  end

  subgraph Infer["Inference"]
    PAT[patterns.py<br/>name → email candidates]
  end

  subgraph Verify["Verification"]
    SMTP[verifier.py<br/>MX · SMTP · catch-all]
    APIV[api_verifier.py<br/>Emailable / Abstract]
    SMTP --> APIV
  end

  WEB -->|POST /api/find| MAIN
  EXT -->|POST /api/find| MAIN

  FIND --> CRAWL
  FIND --> SOCIAL
  FIND --> PUBLIC
  FIND --> EXTRA
  FIND --> PAT
  FIND --> SMTP

  FIND -->|personal · CEO · HR · company| OUT[FindResponse]
```

### Pipeline (one search)

```mermaid
sequenceDiagram
  participant U as UI / Extension
  participant A as FastAPI
  participant D as Discovery
  participant P as Patterns
  participant V as Verifier

  U->>A: POST /api/find (name, domain, optional CEO/HR)
  A->>D: Crawl site · public search · social · WHOIS/sitemap/roles
  D-->>A: Found emails / phones
  A->>P: Generate person + CEO + HR candidates
  P-->>A: Full pattern lists
  A->>V: Verify top candidates (budgeted)
  V-->>A: status + confidence
  A-->>U: Grouped results (personal / CEO / HR / company / phones)
```

---

## Repository layout

```
Email-Finder/
├── backend/                 # FastAPI API
│   ├── app/
│   │   ├── main.py          # HTTP routes, CORS, rate limits
│   │   ├── config.py        # Settings
│   │   ├── models/          # Request / response schemas
│   │   └── services/
│   │       ├── finder.py        # Orchestration + result bucketing
│   │       ├── crawler.py       # Website crawl
│   │       ├── extractors.py    # Emails / phones from HTML
│   │       ├── patterns.py      # Name → email patterns
│   │       ├── verifier.py      # MX / SMTP / scoring
│   │       ├── api_verifier.py  # Emailable / Abstract
│   │       ├── social.py        # LinkedIn / Instagram
│   │       ├── public_sources.py
│   │       ├── extra_sources.py # RDAP, sitemap, Hunter, roles
│   │       └── net_safety.py    # SSRF-safe fetching
│   └── requirements.txt
├── frontend/                # Vite + React web UI
├── extension/               # Chrome MV3 extension
└── render.yaml              # Render web service blueprint
```

---

## Clients

| Client | Role |
|--------|------|
| **Web UI** (`frontend/`) | Full form: person, company, CEO/HR, verification toggles, skeleton loading |
| **Chrome extension** (`extension/`) | Toolbar popup; can prefill from LinkedIn; same API |

Typical hosting split:

- **API** → Render (Python / Uvicorn)
- **Web UI** → Vercel (static Vite build) *or* local `npm run dev`
- **Extension** → Load unpacked (or Chrome Web Store later)

---

## API surface

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/` | Service links |
| `GET` | `/api/health` | Status, version, verifier name |
| `POST` | `/api/find` | Full discovery + verify + grouped results |
| `POST` | `/api/verify` | Single-email check |
| `GET` | `/docs` | OpenAPI (Swagger) |

### Example `POST /api/find`

```json
{
  "url": "https://linkedin.com/in/jane-doe",
  "full_name": "Jane Doe",
  "ceo_name": "Alex Founder",
  "hr_name": "Sam People",
  "company_name": "Acme Inc",
  "company_domain": "acme.com",
  "max_pages": 8,
  "verify_smtp": true,
  "public_search": true
}
```

`url` is optional when `full_name` + company domain/name are provided.

---

## Discovery channels

1. Website crawl (contact / about / team / press …)
2. Public web search
3. LinkedIn / Instagram public HTML (often blocked — name + domain still works)
4. RDAP / WHOIS contacts (noise filtered)
5. Sitemap + PDF / press pages
6. Role inbox guesses
7. Name-pattern inference
8. Optional Hunter.io domain / person finder
9. Mailbox verification (SMTP and/or API)

---

## Safety & limits

- SSRF-aware URL fetching for crawl and public pages  
- Per-IP rate limits on find/verify  
- Cap on mailbox checks per request  
- Optional shared API key for protected deployments  
- Designed for legitimate B2B use of public information — respect site ToS and privacy law  

---

## Quick start (local)

**API**

```bash
cd backend
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8004
```

**Web UI**

```bash
cd frontend
npm install
npm run dev
```

- UI: http://127.0.0.1:5173  
- API docs: http://127.0.0.1:8004/docs  

**Chrome extension:** `chrome://extensions` → Developer mode → Load unpacked → `extension/`

Configuration details live in `backend/.env.example`, `frontend/.env.example`, and `extension/README.md`.
