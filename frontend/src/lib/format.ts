import type { FeeInclusionStatus, MarketplaceSearchResult, MarketplaceStatus } from '../types'

export function formatMoney(cents: number | null | undefined, showDecimals = true): string {
  if (cents === null || cents === undefined) return '—'
  const dollars = cents / 100
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: showDecimals ? 2 : dollars % 1 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  }).format(dollars)
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const dt = new Date(iso).getTime()
  if (Number.isNaN(dt)) return '—'
  const diffSec = Math.max(0, Math.round((Date.now() - dt) / 1000))
  if (diffSec < 10) return 'just now'
  if (diffSec < 60) return `${diffSec}s ago`
  const diffMin = Math.round(diffSec / 60)
  if (diffMin < 60) return `${diffMin}m ago`
  const diffHr = Math.round(diffMin / 60)
  if (diffHr < 24) return `${diffHr}h ago`
  return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

export function feeStatusLabel(status: FeeInclusionStatus): {
  label: string
  tone: 'emerald' | 'amber' | 'slate'
} {
  switch (status) {
    case 'all_in_with_taxes':
      return { label: 'All-in (incl. taxes)', tone: 'emerald' }
    case 'all_in_taxes_unknown':
      return { label: 'All-in · taxes extra', tone: 'emerald' }
    case 'base_before_fees':
      return { label: 'Before fees', tone: 'amber' }
    case 'fee_status_unknown':
      return { label: 'Fees unverified', tone: 'amber' }
    default:
      return { label: 'Unavailable', tone: 'slate' }
  }
}

export function marketplaceStatusLabel(status: MarketplaceStatus): {
  label: string
  tone: 'emerald' | 'blue' | 'amber' | 'slate' | 'red'
} {
  switch (status) {
    case 'verified_live_listings':
      return { label: 'Live listings', tone: 'emerald' }
    case 'event_starting_prices':
      return { label: 'Starting price', tone: 'emerald' }
    case 'event_discovery_only':
      return { label: 'Event link only', tone: 'blue' }
    case 'credentials_required':
      return { label: 'API key required', tone: 'slate' }
    case 'partner_approval_required':
      return { label: 'Partner approval', tone: 'slate' }
    case 'paid_access_required':
      return { label: 'Paid access', tone: 'slate' }
    case 'rate_limited':
      return { label: 'Rate limited', tone: 'amber' }
    case 'temporarily_unavailable':
      return { label: 'Unavailable', tone: 'red' }
    case 'no_match':
      return { label: 'No match', tone: 'slate' }
    case 'direct_link_only':
      return { label: 'Direct link only', tone: 'slate' }
    default:
      return { label: 'Unsupported', tone: 'slate' }
  }
}

export function getUnitPriceCents(r: MarketplaceSearchResult): number | null {
  if (r.cheapestEligibleListing?.allInPriceCents != null) {
    return r.cheapestEligibleListing.allInPriceCents
  }
  return r.advertisedStartingPrice?.pricePerTicketCents ?? null
}

export function safeExternalHref(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' ? url : null
  } catch {
    return null
  }
}

const RECENT_KEY = 'ticketcompare_recent_searches_v1'

export function loadRecentSearches(): Array<{ query: string; quantity: number; timestamp: number }> {
  try {
    const raw = localStorage.getItem(RECENT_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.slice(0, 6)
  } catch {
    return []
  }
}

export function saveRecentSearch(query: string, quantity: number): void {
  const q = query.trim()
  if (!q) return
  try {
    const existing = loadRecentSearches().filter((item) => item.query.toLowerCase() !== q.toLowerCase())
    const next = [{ query: q, quantity, timestamp: Date.now() }, ...existing].slice(0, 6)
    localStorage.setItem(RECENT_KEY, JSON.stringify(next))
  } catch {
    // ignore storage errors
  }
}
