# SignalFind — Email & Contact Finder

Find emails and phone numbers from a **company website**, **LinkedIn profile**, or **Instagram profile**, then raise accuracy with:

1. Page extraction  
2. **Public web discovery**  
3. Pattern inference from person name + domain  
4. **MX + SMTP verification** with optional **API fallback** when port 25 is blocked  

## How accuracy works

| Layer | What it does |
|--------|----------------|
| Extract | Crawl contact/about/team pages; parse `mailto:`, `tel:`, obfuscated emails |
| Public search | DuckDuckGo + fetch top result pages for `@"domain"` / name matches |
| Infer | Generate `first.last@`, `flast@`, etc.; prefer patterns seen on-site |
| Verify | Syntax → MX → SMTP `RCPT TO` → catch-all check → confidence score |
| API fallback | Emailable or Abstract API when SMTP is blocked/inconclusive |

| Status | Meaning |
|--------|---------|
| `valid` | Mailbox confirmed (SMTP or API) and not catch-all |
| `catch_all` | Domain accepts any mailbox; weaker confidence unless also found publicly |
| `risky` | Deliverable but role-based (`info@`, `sales@`, …) |
| `unknown` | Inconclusive |
| `invalid` | Bad syntax, no MX, or rejected |

### LinkedIn / Instagram

These platforms often block scrapers. Best workflow:

1. Paste the profile URL  
2. Enter **full name** + **company domain** (or company name)  
3. SignalFind still runs pattern generation + public search + verification  

You can also search with **name + company only** (no URL).

## Result categories

Results are split so company inboxes are never confused with a person:

| Section | What it contains |
|--------|-------------------|
| **Personal** | Pattern guesses for the employee you looked up (`person@company`) |
| **CEO** | Title inboxes (`ceo@`, …) plus named CEO pattern guesses if you enter a CEO name |
| **HR** | Title inboxes (`hr@`, `people@`, …) plus named HR pattern guesses |
| **Company** | Other role inboxes (`info@`, `sales@`, `careers@`, …) |
| **Other** | Off-domain / unclassified emails |

Optional form fields: **CEO name** and **HR name** generate full person@company pattern lists for those roles.

## Quick start

### Backend

```bash
cd backend
python -m venv .venv
# Windows:
.\.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8001
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

- App: http://127.0.0.1:5173  
- API docs: http://127.0.0.1:8001/docs  

## Optional API keys

Edit `backend/.env`:

```env
EMAIL_VERIFIER_PROVIDER=emailable
EMAIL_VERIFIER_API_KEY=your_emailable_key

# Optional but strong for company email discovery (50 free credits/month)
HUNTER_API_KEY=your_hunter_key
```

- Emailable / Abstract — mailbox verification when SMTP port 25 is blocked  
- Hunter.io — domain search + person email finder (best for companies that hide emails on-site)  

### Discovery channels now used

1. Website crawl (contact/about/team/press/…)  
2. Public web search (`@"domain"`, GitHub/PDF/site queries)  
3. RDAP/WHOIS contacts  
4. Sitemap + PDF/press pages  
5. Role inboxes (`info@`, `press@`, …)  
6. Name-pattern inference + SMTP/API verify  
7. Optional Hunter domain/email finder  
8. Invalid candidates are still shown (not hidden)  

## API

### `POST /api/find`

```json
{
  "url": "https://linkedin.com/in/jane-doe",
  "full_name": "Jane Doe",
  "company_name": "Acme Inc",
  "company_domain": "acme.com",
  "max_pages": 8,
  "verify_smtp": true,
  "public_search": true
}
```

`url` can be omitted if `full_name` + (`company_domain` or `company_name`) are provided.

### `POST /api/verify`

```json
{
  "email": "jane.doe@acme.com",
  "check_smtp": true
}
```

## Responsible use

Use for legitimate B2B outreach on publicly available information. Respect website terms, privacy laws (GDPR/CCPA), and platform ToS.
