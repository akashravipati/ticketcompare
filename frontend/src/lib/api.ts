import type { CanonicalEvent, ComparisonResult, ProviderHealth, SearchResponse } from '../types'

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init)
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`
    try {
      const err = await resp.json()
      if (err?.detail) detail = String(err.detail)
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  return resp.json() as Promise<T>
}

export function fetchFeaturedEvents(limit = 6): Promise<CanonicalEvent[]> {
  return fetchJson<CanonicalEvent[]>(`/api/events/featured?limit=${limit}`)
}

export function searchEvents(query: string, limit = 18): Promise<SearchResponse> {
  return fetchJson<SearchResponse>(`/api/events/search?q=${encodeURIComponent(query)}&limit=${limit}`)
}

export function fetchEvent(eventId: string): Promise<CanonicalEvent> {
  return fetchJson<CanonicalEvent>(`/api/events/${encodeURIComponent(eventId)}`)
}

export function startComparison(
  eventId: string,
  quantity: number,
  requireAdjacent: boolean,
): Promise<ComparisonResult> {
  return fetchJson<ComparisonResult>('/api/compare', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ event_id: eventId, quantity, require_adjacent: requireAdjacent }),
  })
}

export function refreshComparison(searchId: string): Promise<ComparisonResult> {
  return fetchJson<ComparisonResult>(`/api/compare/${encodeURIComponent(searchId)}/refresh`, {
    method: 'POST',
  })
}

export function fetchMarketplaceStatus(): Promise<ProviderHealth[]> {
  return fetchJson<ProviderHealth[]>('/api/marketplaces/status')
}
