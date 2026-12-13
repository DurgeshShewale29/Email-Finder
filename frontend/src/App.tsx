import { useEffect, useMemo, useState, type FormEvent } from 'react'
import {
  AtSign,
  Copy,
  Globe2,
  Phone,
  Search,
  ShieldCheck,
} from 'lucide-react'
import { fetchHealth, findContacts } from './api'
import type { ContactHit, FindResponse, HealthResponse, VerificationStatus } from './types'
import './App.css'

function statusLabel(status?: VerificationStatus | null): string {
  if (!status) return 'unchecked'
  return status.replace('_', ' ')
}

function detectInputKind(url: string): 'linkedin' | 'instagram' | 'website' | 'empty' {
  const value = url.trim().toLowerCase()
  if (!value) return 'empty'
  if (value.includes('linkedin.com')) return 'linkedin'
  if (value.includes('instagram.com')) return 'instagram'
  return 'website'
}

/** Turn https://www.xoriant.com/ into xoriant.com for the domain field. */
function normalizeDomainInput(value: string): string {
  const raw = value.trim()
  if (!raw) return ''
  try {
    const withScheme = raw.includes('://') ? raw : `https://${raw}`
    const host = new URL(withScheme).hostname.toLowerCase()
    return host.replace(/^www\./, '')
  } catch {
    return raw
      .replace(/^https?:\/\//i, '')
      .replace(/^www\./i, '')
      .split('/')[0]
      .split('?')[0]
      .toLowerCase()
  }
}

function ResultItem({ item }: { item: ContactHit }) {
  const [copied, setCopied] = useState(false)

  async function copyValue() {
    await navigator.clipboard.writeText(item.value)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1200)
  }

  return (
    <li className="item">
      <div className="item-top">
        <div className="value">{item.value}</div>
        <div className="item-actions">
          {item.status ? (
            <span className={`badge ${item.status}`}>{statusLabel(item.status)}</span>
          ) : null}
          <span className="confidence">{item.confidence.toFixed(0)}% confidence</span>
          <button type="button" className="btn btn-ghost btn-compact" onClick={copyValue}>
            <Copy size={14} />
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
      </div>
      <div className="meta">
        {item.kind ? <span className="pill">{item.kind}</span> : null}
        {item.pattern ? <span className="pill">pattern: {item.pattern}</span> : null}
        {item.source_types.map((s) => (
          <span className="pill" key={`${item.value}-${s}`}>
            {s}
          </span>
        ))}
      </div>
    </li>
  )
}

function Spinner({ className = '' }: { className?: string }) {
  return <span className={`spinner ${className}`.trim()} aria-hidden />
}

function ResultsSkeleton() {
  return (
    <section className="results results-skeleton" aria-busy="true" aria-live="polite">
      <div className="summary">
        <span className="skel skel-pill" />
        <span className="skel skel-pill" />
        <span className="skel skel-pill" />
      </div>
      <p className="status-line loading-status">
        <Spinner />
        Searching & verifying contacts… first Render request can take up to a minute.
      </p>
      {[0, 1, 2].map((section) => (
        <div className="section" key={section}>
          <div className="section-head">
            <span className="skel skel-title" />
            <span className="skel skel-pill" />
          </div>
          <ul className="list">
            {[0, 1, 2].map((row) => (
              <li className="item" key={row}>
                <div className="item-top">
                  <span className="skel skel-value" />
                  <div className="item-actions">
                    <span className="skel skel-badge" />
                    <span className="skel skel-conf" />
                    <span className="skel skel-btn" />
                  </div>
                </div>
                <div className="meta">
                  <span className="skel skel-pill" />
                  <span className="skel skel-pill" />
                </div>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  )
}

export default function App() {
  const [url, setUrl] = useState('')
  const [fullName, setFullName] = useState('')
  const [ceoName, setCeoName] = useState('')
  const [hrName, setHrName] = useState('')
  const [companyName, setCompanyName] = useState('')
  const [companyDomain, setCompanyDomain] = useState('')
  const [verifySmtp, setVerifySmtp] = useState(true)
  const [publicSearch, setPublicSearch] = useState(true)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<FindResponse | null>(null)
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)

  const inputKind = useMemo(() => detectInputKind(url), [url])
  const socialMode = inputKind === 'linkedin' || inputKind === 'instagram'
  const canSubmit =
    Boolean(url.trim()) ||
    Boolean(fullName.trim() && (companyDomain.trim() || companyName.trim()))

  useEffect(() => {
    void fetchHealth().then((data) => {
      setHealth(data)
      setHealthError(
        data
          ? null
          : 'API unreachable — on Vercel set VITE_API_BASE to your Render URL, redeploy, wait for Render wake-up, then refresh.',
      )
    })
  }, [])

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)
    setLoading(true)
    setResult(null)
    try {
      const domain = normalizeDomainInput(companyDomain)
      const data = await findContacts({
        url: url.trim() || undefined,
        full_name: fullName.trim() || undefined,
        ceo_name: ceoName.trim() || undefined,
        hr_name: hrName.trim() || undefined,
        company_name: companyName.trim() || undefined,
        company_domain: domain || undefined,
        max_pages: 8,
        verify_smtp: verifySmtp,
        public_search: publicSearch,
      })
      if (domain && domain !== companyDomain.trim()) {
        setCompanyDomain(domain)
      }
      setResult(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="app">
      <header className="hero">
        <div className="brand">
          <span className="brand-mark" aria-hidden />
          Email Finder
        </div>
        <h1>Find a person&apos;s work email at their company.</h1>
        <p>
          Enter the person&apos;s name and company (website / LinkedIn / Instagram). We
          look up that person@company — company role inboxes are listed separately.
        </p>
        {health ? (
          <div className="summary">
            <span className="pill">api v{health.version}</span>
            <span className="pill">
              verifier: {health.api_verifier === 'none' ? 'local SMTP' : health.api_verifier}
            </span>
            <span className="pill">
              public search: {health.public_search ? 'on' : 'off'}
            </span>
          </div>
        ) : null}
        {healthError ? <div className="error">{healthError}</div> : null}
      </header>

      <section className="panel">
        <form className="form-grid" onSubmit={onSubmit} autoComplete="off">
          <div className="field">
            <label htmlFor="url">Website / LinkedIn / Instagram URL (optional if name + company)</label>
            <input
              id="url"
              type="text"
              name="signalfind-url"
              autoComplete="off"
              placeholder="https://company.com or linkedin.com/in/..."
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </div>

          {socialMode ? (
            <div className="guide">
              <strong>{inputKind === 'linkedin' ? 'LinkedIn' : 'Instagram'} tip:</strong>{' '}
              profiles are often blocked. Add the person&apos;s <em>full name</em> and{' '}
              <em>company domain</em> (or company name) for accurate pattern + verification.
            </div>
          ) : null}

          <div className="row">
            <div className="field">
              <label htmlFor="name">Person name (the employee you want to find)</label>
              <input
                id="name"
                type="text"
                name="signalfind-person"
                autoComplete="off"
                placeholder="Durgesh Shewale"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="domain">Company domain (where they work)</label>
              <input
                id="domain"
                type="text"
                name="signalfind-domain"
                autoComplete="off"
                placeholder="finastra.com"
                value={companyDomain}
                onChange={(e) => setCompanyDomain(e.target.value)}
              />
            </div>
          </div>

          <div className="field">
            <label htmlFor="company">Company name (optional)</label>
            <input
              id="company"
              type="text"
              name="signalfind-company"
              autoComplete="off"
              placeholder="Finastra"
              value={companyName}
              onChange={(e) => setCompanyName(e.target.value)}
            />
          </div>

          <div className="row">
            <div className="field">
              <label htmlFor="ceo">CEO name (optional — for named CEO guesses)</label>
              <input
                id="ceo"
                type="text"
                name="signalfind-ceo"
                autoComplete="off"
                placeholder="e.g. Simon Paris"
                value={ceoName}
                onChange={(e) => setCeoName(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="hr">HR name (optional — for named HR guesses)</label>
              <input
                id="hr"
                type="text"
                name="signalfind-hr"
                autoComplete="off"
                placeholder="e.g. Jane Smith"
                value={hrName}
                onChange={(e) => setHrName(e.target.value)}
              />
            </div>
          </div>

          <div className="options">
            <div className="toggles">
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={verifySmtp}
                  onChange={(e) => setVerifySmtp(e.target.checked)}
                />
                <ShieldCheck size={16} />
                Mailbox verification (SMTP + API fallback)
              </label>
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={publicSearch}
                  onChange={(e) => setPublicSearch(e.target.checked)}
                />
                <Globe2 size={16} />
                Public web discovery
              </label>
            </div>
            <div className="actions">
              <button
                className={`btn btn-primary${loading ? ' is-loading' : ''}`}
                type="submit"
                disabled={loading || !canSubmit}
              >
                {loading ? <Spinner className="spinner-on-primary" /> : <Search size={16} aria-hidden />}
                {loading ? 'Finding…' : 'Find contacts'}
              </button>
            </div>
          </div>
        </form>

        {error ? <div className="error">{error}</div> : null}
      </section>

      {loading ? <ResultsSkeleton /> : null}

      {!loading && result ? (
        <section className="results">
          <div className="summary">
            {result.source_kind ? (
              <span className="pill">source: {result.source_kind}</span>
            ) : null}
            {result.resolved_domain ? (
              <span className="pill">domain: {result.resolved_domain}</span>
            ) : null}
            {result.person_name ? (
              <span className="pill">person: {result.person_name}</span>
            ) : null}
            {result.company_name ? (
              <span className="pill">company: {result.company_name}</span>
            ) : null}
            {result.lookup_target ? (
              <span className="pill">looking up: {result.lookup_target}</span>
            ) : null}
            <span className="pill">{result.pages_scanned.length} pages scanned</span>
            {result.verification_backend ? (
              <span className="pill">{result.verification_backend}</span>
            ) : null}
          </div>

          {result.summary ? <p className="status-line">{result.summary}</p> : null}

          <div className="section">
            <div className="section-head">
              <h2>
                <AtSign size={16} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                Personal email (person @ company)
              </h2>
              <span className="pill">{(result.personal_emails ?? []).length}</span>
            </div>
            {(result.personal_emails ?? []).length === 0 ? (
              <p className="empty">
                No personal mailbox confirmed yet for this person at the company domain.
              </p>
            ) : (
              <ul className="list">
                {(result.personal_emails ?? []).map((email) => (
                  <ResultItem key={email.value} item={email} />
                ))}
              </ul>
            )}
          </div>

          <div className="section">
            <div className="section-head">
              <h2>
                <AtSign size={16} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                CEO emails (title + named guesses)
              </h2>
              <span className="pill">{(result.ceo_emails ?? []).length}</span>
            </div>
            {(result.ceo_emails ?? []).length === 0 ? (
              <p className="empty">
                No CEO candidates yet. Title inboxes like ceo@ appear when a company domain
                is known; add a CEO name for person-pattern guesses.
              </p>
            ) : (
              <ul className="list">
                {(result.ceo_emails ?? []).map((email) => (
                  <ResultItem key={email.value} item={email} />
                ))}
              </ul>
            )}
          </div>

          <div className="section">
            <div className="section-head">
              <h2>
                <AtSign size={16} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                HR emails (title + named guesses)
              </h2>
              <span className="pill">{(result.hr_emails ?? []).length}</span>
            </div>
            {(result.hr_emails ?? []).length === 0 ? (
              <p className="empty">
                No HR candidates yet. Title inboxes like hr@ appear when a company domain is
                known; add an HR name for person-pattern guesses.
              </p>
            ) : (
              <ul className="list">
                {(result.hr_emails ?? []).map((email) => (
                  <ResultItem key={email.value} item={email} />
                ))}
              </ul>
            )}
          </div>

          <div className="section">
            <div className="section-head">
              <h2>
                <AtSign size={16} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                Other company / role inboxes
              </h2>
              <span className="pill">{(result.company_emails ?? []).length}</span>
            </div>
            {(result.company_emails ?? []).length === 0 ? (
              <p className="empty">No other company role inboxes found.</p>
            ) : (
              <ul className="list">
                {(result.company_emails ?? []).map((email) => (
                  <ResultItem key={email.value} item={email} />
                ))}
              </ul>
            )}
          </div>

          {(result.other_emails ?? []).length > 0 ? (
            <div className="section">
              <div className="section-head">
                <h2>
                  <AtSign size={16} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                  Other / off-domain emails
                </h2>
                <span className="pill">{(result.other_emails ?? []).length}</span>
              </div>
              <ul className="list">
                {(result.other_emails ?? []).map((email) => (
                  <ResultItem key={email.value} item={email} />
                ))}
              </ul>
            </div>
          ) : null}

          <div className="section">
            <div className="section-head">
              <h2>
                <Phone size={16} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                Phone numbers
              </h2>
              <span className="pill">{result.phones.length}</span>
            </div>
            {result.phones.length === 0 ? (
              <p className="empty">No phone numbers found on public pages.</p>
            ) : (
              <ul className="list">
                {result.phones.map((phone) => (
                  <ResultItem key={phone.value} item={phone} />
                ))}
              </ul>
            )}
          </div>
        </section>
      ) : null}

      <p className="footer-note">
        For LinkedIn/Instagram, name + company domain gives the best results. If port 25 is
        blocked, set <code>EMAIL_VERIFIER_PROVIDER</code> and <code>EMAIL_VERIFIER_API_KEY</code>{' '}
        in <code>backend/.env</code> (Emailable or Abstract) for API verification fallback.
      </p>
    </div>
  )
}
