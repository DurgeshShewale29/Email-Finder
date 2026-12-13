import type { FindRequest, FindResponse, HealthResponse } from './types'

const RENDER_API = 'https://email-finder-au9a.onrender.com'
const API_BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/$/, '')
const API_KEY = import.meta.env.VITE_API_KEY ?? ''
const DEFAULT_TIMEOUT_MS = 90_000

/** Local Vite can use empty base (proxy). Hosted UI must hit Render. */
export function resolveApiBase(): string {
  if (API_BASE) return API_BASE
  if (typeof window === 'undefined') return RENDER_API
  const host = window.location.hostname
  if (host === 'localhost' || host === '127.0.0.1') return ''
  return RENDER_API
}

function apiHeaders(json = false): HeadersInit {
  const headers: Record<string, string> = {}
  if (json) headers['Content-Type'] = 'application/json'
  if (API_KEY) headers['X-API-Key'] = API_KEY
  return headers
}

async function fetchWithTimeout(
  input: string,
  init: RequestInit = {},
  timeoutMs = DEFAULT_TIMEOUT_MS,
): Promise<Response> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    return await fetch(input, { ...init, signal: controller.signal })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new Error(
        'Request timed out — Render free tier may be waking up. Retry in a moment.',
      )
    }
    throw err
  } finally {
    window.clearTimeout(timer)
  }
}

function parseErrorDetail(data: unknown, fallback: string): string {
  if (!data || typeof data !== 'object') return fallback
  const detail = (data as { detail?: unknown }).detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return (
      detail
        .map((d: { msg?: string }) => d.msg)
        .filter(Boolean)
        .join('; ') || fallback
    )
  }
  return fallback
}

export async function findContacts(payload: FindRequest): Promise<FindResponse> {
  const base = resolveApiBase()
  const response = await fetchWithTimeout(`${base}/api/find`, {
    method: 'POST',
    headers: apiHeaders(true),
    body: JSON.stringify(payload),
  })

  if (!response.ok) {
    let detail =
      response.status === 429
        ? 'Rate limit exceeded. Try again shortly.'
        : response.status === 401
          ? 'API key rejected. Check VITE_API_KEY / API_ACCESS_KEY.'
          : 'Search failed'
    try {
      const data = await response.json()
      detail = parseErrorDetail(data, detail)
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }

  return response.json()
}

export async function fetchHealth(): Promise<HealthResponse | null> {
  try {
    const base = resolveApiBase()
    const response = await fetchWithTimeout(
      `${base}/api/health`,
      { headers: apiHeaders() },
      45_000,
    )
    if (!response.ok) return null
    return response.json()
  } catch {
    return null
  }
}
