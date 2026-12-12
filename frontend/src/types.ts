export type VerificationStatus =
  | 'valid'
  | 'invalid'
  | 'catch_all'
  | 'unknown'
  | 'risky'

export type SourceType =
  | 'website'
  | 'linkedin'
  | 'instagram'
  | 'pattern'
  | 'public_page'
  | 'public_search'
  | 'role'
  | 'whois'
  | 'hunter'
  | 'sitemap'

export interface ContactHit {
  value: string
  type: 'email' | 'phone'
  confidence: number
  status?: VerificationStatus | null
  kind?: 'personal' | 'ceo' | 'hr' | 'company' | 'other'
  sources: string[]
  source_types: SourceType[]
  pattern?: string | null
  notes: string[]
}

export interface FindResponse {
  input_url?: string | null
  resolved_domain?: string | null
  person_name?: string | null
  company_name?: string | null
  source_kind?: string | null
  lookup_target?: string | null
  emails: ContactHit[]
  personal_emails?: ContactHit[]
  ceo_emails?: ContactHit[]
  hr_emails?: ContactHit[]
  company_emails?: ContactHit[]
  other_emails?: ContactHit[]
  phones: ContactHit[]
  pages_scanned: string[]
  warnings: string[]
  summary?: string | null
  verification_backend?: string | null
}

export interface FindRequest {
  url?: string
  full_name?: string
  ceo_name?: string
  hr_name?: string
  company_name?: string
  company_domain?: string
  max_pages: number
  verify_smtp: boolean
  public_search: boolean
}

export interface HealthResponse {
  status: string
  version: string
  api_verifier: string
  public_search: boolean
}
