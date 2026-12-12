import type { FindRequest, FindResponse, HealthResponse } from './types'

const API_BASE = import.meta.env.VITE_API_BASE ?? ''

export async function findContacts(payload: FindRequest): Promise<FindResponse> {
  const response = await fetch(`${API_BASE}/api/find`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })

  if (!response.ok) {
    let detail = 'Search failed'
    try {
      const data = await response.json()
      if (typeof data.detail === 'string') {
        detail = data.detail
      } else if (Array.isArray(data.detail)) {
        detail = data.detail.map((d: { msg?: string }) => d.msg).filter(Boolean).join('; ') || detail
      }
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }

  return response.json()
}

export async function fetchHealth(): Promise<HealthResponse | null> {
  try {
    const response = await fetch(`${API_BASE}/api/health`)
    if (!response.ok) return null
    return response.json()
  } catch {
    return null
  }
}
