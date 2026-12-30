import {
  AlertTriangle,
  ArrowLeft,
  Calendar,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  Filter,
  Info,
  Loader2,
  MapPin,
  RefreshCw,
  ShieldCheck,
  Users,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { refreshComparison, startComparison } from '../lib/api'
import {
  feeStatusLabel,
  formatMoney,
  formatRelativeTime,
  getUnitPriceCents,
  marketplaceStatusLabel,
  safeExternalHref,
} from '../lib/format'
import type { ComparisonResult, MarketplaceSearchResult } from '../types'
import { Badge } from './Badge'

interface ComparisonPageProps {
  eventId: string
  initialQuantity: number
  initialAdjacent: boolean
  onBack: () => void
  onUpdateUrlParams: (qty: number, adj: boolean) => void
}

type SortMode =
  | 'comparable_asc'
  | 'advertised_asc'
  | 'total_asc'
  | 'name_asc'
  | 'updated_desc'

export function ComparisonPage({
  eventId,
  initialQuantity,
  initialAdjacent,
  onBack,
  onUpdateUrlParams,
}: ComparisonPageProps) {
  const [quantity, setQuantity] = useState(initialQuantity)
  const [requireAdjacent, setRequireAdjacent] = useState(initialAdjacent)
  const [comparison, setComparison] = useState<ComparisonResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const [sortMode, setSortMode] = useState<SortMode>('comparable_asc')
  const [maxPriceInput, setMaxPriceInput] = useState('')
  const [allInOnly, setAllInOnly] = useState(false)
  const [sectionFilter, setSectionFilter] = useState('')
  const [showFilters, setShowFilters] = useState(false)
  const esRef = useRef<EventSource | null>(null)

  const connectStream = (searchId: string) => {
    if (esRef.current) {
      esRef.current.close()
      esRef.current = null
    }
    const es = new EventSource(`/api/compare/${encodeURIComponent(searchId)}/stream`)
    esRef.current = es

    es.addEventListener('snapshot', (evt) => {
      try {
        const data = JSON.parse((evt as MessageEvent).data) as ComparisonResult
        setComparison(data)
        setLoading(false)
      } catch {
        // ignore parse issues
      }
    })

    es.addEventListener('marketplace_status', (evt) => {
      try {
        const payload = JSON.parse((evt as MessageEvent).data) as { result: MarketplaceSearchResult }
        setComparison((prev) => {
          if (!prev) return prev
          return {
            ...prev,
            results: prev.results.map((r) =>
              r.marketplace === payload.result.marketplace ? payload.result : r,
            ),
          }
        })
      } catch {
        // ignore
      }
    })

    es.addEventListener('marketplace_update', (evt) => {
      try {
        const payload = JSON.parse((evt as MessageEvent).data) as {
          result: MarketplaceSearchResult
          summary: ComparisonResult
        }
        setComparison(payload.summary)
      } catch {
        // ignore
      }
    })

    es.addEventListener('complete', (evt) => {
      try {
        const data = JSON.parse((evt as MessageEvent).data) as ComparisonResult
        setComparison(data)
        setLoading(false)
        setRefreshing(false)
      } catch {
        // ignore
      }
      es.close()
      if (esRef.current === es) esRef.current = null
    })

    es.onerror = () => {
      es.close()
      if (esRef.current === es) esRef.current = null
      setLoading(false)
      setRefreshing(false)
    }
  }

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    onUpdateUrlParams(quantity, requireAdjacent)

    startComparison(eventId, quantity, requireAdjacent)
      .then((initial) => {
        if (cancelled) return
        setComparison(initial)
        setLoading(false)
        connectStream(initial.searchId)
      })
      .catch((e) => {
        if (cancelled) return
        setError(e instanceof Error ? e.message : 'Unable to start comparison')
        setLoading(false)
      })

    return () => {
      cancelled = true
      if (esRef.current) {
        esRef.current.close()
        esRef.current = null
      }
    }
  }, [eventId, quantity, requireAdjacent])

  const handleRefresh = async () => {
    if (!comparison) return
    setRefreshing(true)
    setError(null)
    try {
      const next = await refreshComparison(comparison.searchId)
      setComparison(next)
      connectStream(next.searchId)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Refresh failed')
      setRefreshing(false)
    }
  }

  const maxPriceCents = useMemo(() => {
    const val = Number.parseFloat(maxPriceInput)
    return Number.isFinite(val) && val > 0 ? Math.round(val * 100) : null
  }, [maxPriceInput])

  const { comparableRows, nonComparableRows, otherRows } = useMemo(() => {
    if (!comparison) return { comparableRows: [], nonComparableRows: [], otherRows: [] }
    const comp: MarketplaceSearchResult[] = []
    const nonComp: MarketplaceSearchResult[] = []
    const other: MarketplaceSearchResult[] = []

    const secNeedle = sectionFilter.trim().toLowerCase()

    for (const r of comparison.results) {
      const price = getUnitPriceCents(r)
      if (price != null && maxPriceCents != null && price > maxPriceCents) {
        continue
      }
      if (secNeedle) {
        const hasSec = r.eligibleListings.some((l) => (l.section || '').toLowerCase().includes(secNeedle))
        if (!hasSec && price != null) continue
      }

      if (price != null && r.isComparable) {
        comp.push(r)
      } else if (price != null && !r.isComparable) {
        if (!allInOnly) nonComp.push(r)
      } else {
        if (!allInOnly) other.push(r)
      }
    }

    const sortFn = (a: MarketplaceSearchResult, b: MarketplaceSearchResult) => {
      const pa = getUnitPriceCents(a) ?? Number.MAX_SAFE_INTEGER
      const pb = getUnitPriceCents(b) ?? Number.MAX_SAFE_INTEGER
      if (sortMode === 'name_asc') return a.marketplaceName.localeCompare(b.marketplaceName)
      if (sortMode === 'updated_desc') {
        return new Date(b.retrievedAt).getTime() - new Date(a.retrievedAt).getTime()
      }
      if (sortMode === 'total_asc') {
        const ta = a.advertisedStartingPrice?.estimatedTotalCents ?? Number.MAX_SAFE_INTEGER
        const tb = b.advertisedStartingPrice?.estimatedTotalCents ?? Number.MAX_SAFE_INTEGER
        return ta - tb || a.marketplaceName.localeCompare(b.marketplaceName)
      }
      return pa - pb || a.marketplaceName.localeCompare(b.marketplaceName)
    }

    comp.sort(sortFn)
    nonComp.sort(sortFn)
    other.sort((a, b) => {
      // Discovery-only first, then searching/queued, then credentials, partner, direct link
      const order = (r: MarketplaceSearchResult) => {
        if (r.progressState === 'searching' || r.progressState === 'queued') return 0
        if (r.status === 'event_discovery_only' && r.purchaseUrlType === 'event') return 1
        if (r.status === 'event_discovery_only') return 2
        if (r.status === 'no_match') return 3
        if (r.status === 'credentials_required') return 4
        if (r.status === 'partner_approval_required') return 5
        return 6
      }
      return order(a) - order(b) || a.tier - b.tier || a.marketplaceName.localeCompare(b.marketplaceName)
    })

    return { comparableRows: comp, nonComparableRows: nonComp, otherRows: other }
  }, [comparison, maxPriceCents, allInOnly, sectionFilter, sortMode])

  const ev = comparison?.canonicalEvent
  const cheaperNonCompExists =
    comparison &&
    comparison.cheapestComparablePriceCents != null &&
    comparison.lowestAdvertisedPriceCents != null &&
    comparison.lowestAdvertisedPriceCents < comparison.cheapestComparablePriceCents &&
    comparison.lowestAdvertisedMarketplace !== comparison.cheapestComparableMarketplace

  if (error && !comparison) {
    return (
      <main className="mx-auto max-w-5xl px-4 py-10 sm:px-6">
        <button
          type="button"
          onClick={onBack}
          className="mb-4 inline-flex items-center gap-1.5 text-sm font-medium text-gray-600 hover:text-gray-900"
        >
          <ArrowLeft className="h-4 w-4" /> Back to search
        </button>
        <div className="rounded-2xl border border-red-200 bg-red-50 p-6 text-red-900">
          <h2 className="font-semibold">Could not load comparison</h2>
          <p className="mt-1 text-sm text-red-700">{error}</p>
        </div>
      </main>
    )
  }

  return (
    <main className="mx-auto max-w-6xl px-4 py-6 sm:px-6 sm:py-8">
      <button
        type="button"
        onClick={onBack}
        className="mb-4 inline-flex items-center gap-1.5 text-sm font-medium text-gray-600 transition-colors hover:text-gray-900"
      >
        <ArrowLeft className="h-4 w-4" /> Back to events
      </button>

      {/* Event header */}
      {ev ? (
        <div className="mb-5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="blue">{ev.league}</Badge>
            {ev.postseason && <Badge tone="amber">Postseason</Badge>}
            {ev.neutralSite && <Badge tone="slate">Neutral site</Badge>}
            <span className="text-xs font-medium capitalize text-gray-500">
              {ev.status.replace('_', ' ')}
            </span>
          </div>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-gray-900 sm:text-3xl">
            {ev.name}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-sm text-gray-600">
            <span className="inline-flex items-center gap-1.5">
              <Calendar className="h-4 w-4 text-gray-400" />
              {ev.localDateDisplay}
              {ev.localTimeDisplay ? ` · ${ev.localTimeDisplay}` : ''}
            </span>
            <span className="inline-flex items-center gap-1.5">
              <MapPin className="h-4 w-4 text-gray-400" />
              {ev.venue}
              {ev.city ? `, ${ev.city}${ev.state ? `, ${ev.state}` : ''}` : ''}
            </span>
          </div>
        </div>
      ) : (
        <div className="mb-5 h-20 animate-pulse rounded-2xl bg-gray-200/70" />
      )}

      {/* Hero summary card (Google Flights style) */}
      {comparison && (
        <section className="mb-6 rounded-2xl border border-gray-200 bg-white p-5 shadow-sm sm:p-6">
          <div className="flex flex-col gap-5 md:flex-row md:items-center md:justify-between">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 text-xs font-medium">
                {comparison.complete ? (
                  <span className="inline-flex items-center gap-1 text-emerald-700">
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Checked {comparison.marketplacesChecked}/{comparison.marketplacesTotal} marketplaces
                    {comparison.durationMs != null ? ` in ${(comparison.durationMs / 1000).toFixed(1)}s` : ''}
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1.5 text-blue-700">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Checking marketplaces ({comparison.marketplacesChecked}/{comparison.marketplacesTotal})…
                  </span>
                )}
                <span className="text-gray-300">·</span>
                <span className="inline-flex items-center gap-1 text-gray-500">
                  <Clock className="h-3.5 w-3.5" />
                  Updated {formatRelativeTime(comparison.completedAt || comparison.startedAt)}
                </span>
              </div>

              {comparison.cheapestComparablePriceCents != null ? (
                <div className="mt-3">
                  <div className="text-xs font-semibold uppercase tracking-wide text-emerald-700">
                    Cheapest verified all-in starting price
                  </div>
                  <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                    <span className="text-3xl font-bold tracking-tight tabular-nums text-gray-900 sm:text-4xl">
                      {formatMoney(comparison.cheapestComparablePriceCents, false)}
                    </span>
                    <span className="text-sm text-gray-500">
                      per ticket on{' '}
                      <strong className="font-semibold text-gray-900">
                        {comparison.cheapestComparableMarketplaceName}
                      </strong>
                    </span>
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-gray-600">
                    <span className="tabular-nums">
                      Est. total for {quantity}:{' '}
                      <strong className="text-gray-900">
                        {formatMoney(comparison.cheapestComparableTotalCents)}
                      </strong>
                    </span>
                    <Badge tone="emerald">
                      <ShieldCheck className="h-3 w-3" />
                      Mandatory fees included · taxes extra
                    </Badge>
                  </div>
                </div>
              ) : comparison.complete ? (
                <div className="mt-3">
                  <div className="text-lg font-semibold text-gray-900">
                    No verified comparable all-in price available yet
                  </div>
                  <p className="mt-1 text-sm text-gray-600">
                    Check any unverified starting prices or direct marketplace links below.
                  </p>
                </div>
              ) : (
                <div className="mt-3 flex items-center gap-2 text-base font-medium text-gray-700">
                  <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
                  Finding the cheapest verified ticket…
                </div>
              )}
            </div>

            {safeExternalHref(comparison.cheapestComparableUrl) && (
              <div className="shrink-0">
                <a
                  href={safeExternalHref(comparison.cheapestComparableUrl)!}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-5 py-3 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-blue-700 md:w-auto"
                >
                  Buy on {comparison.cheapestComparableMarketplaceName}
                  <ExternalLink className="h-4 w-4" />
                </a>
                <p className="mt-1.5 text-center text-[11px] text-gray-500">
                  Verify exact seats &amp; quantity at checkout
                </p>
              </div>
            )}
          </div>

          {/* Transparent callout when an unverified price looks lower */}
          {cheaperNonCompExists && (
            <div className="mt-4 flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50/80 px-3.5 py-2.5 text-xs text-amber-900">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              <div>
                <strong>{comparison.lowestAdvertisedMarketplaceName}</strong> lists a lower unverified price of{' '}
                <strong className="tabular-nums">
                  {formatMoney(comparison.lowestAdvertisedPriceCents)}
                </strong>
                , but its mandatory fee inclusion or admission eligibility could not be verified. It is shown separately below so you don&apos;t compare apples to oranges.
              </div>
            </div>
          )}

          {/* Live progressive status strip while running */}
          {!comparison.complete && (
            <div className="mt-4 flex flex-wrap gap-1.5 border-t border-gray-100 pt-3">
              {comparison.results.map((r) => (
                <span
                  key={r.marketplace}
                  className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium ${
                    r.progressState === 'completed'
                      ? 'bg-emerald-50 text-emerald-800'
                      : r.progressState === 'searching'
                        ? 'bg-blue-50 text-blue-700'
                        : r.progressState === 'failed'
                          ? 'bg-red-50 text-red-700'
                          : 'bg-gray-100 text-gray-500'
                  }`}
                >
                  {r.progressState === 'searching' && <Loader2 className="h-3 w-3 animate-spin" />}
                  {r.marketplaceName}
                </span>
              ))}
            </div>
          )}
        </section>
      )}

      {/* Controls bar: quantity, adjacent, sort, filters, refresh */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-sm shadow-xs">
            <Users className="h-4 w-4 text-gray-400" />
            <select
              value={quantity}
              onChange={(e) => setQuantity(Number(e.target.value))}
              aria-label="Number of tickets"
              className="bg-transparent font-medium text-gray-900 focus:outline-none"
            >
              {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
                <option key={n} value={n}>
                  {n} {n === 1 ? 'ticket' : 'tickets'}
                </option>
              ))}
            </select>
          </label>

          {quantity > 1 && (
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-700 shadow-xs">
              <input
                type="checkbox"
                checked={requireAdjacent}
                onChange={(e) => setRequireAdjacent(e.target.checked)}
                className="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
              />
              Seats together preferred
            </label>
          )}

          <button
            type="button"
            onClick={() => setShowFilters((s) => !s)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${
              showFilters || maxPriceCents || allInOnly || sectionFilter
                ? 'border-blue-300 bg-blue-50 text-blue-700'
                : 'border-gray-200 bg-white text-gray-700 hover:bg-gray-50'
            }`}
          >
            <Filter className="h-3.5 w-3.5" />
            Filters
          </button>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={sortMode}
            onChange={(e) => setSortMode(e.target.value as SortMode)}
            aria-label="Sort results"
            className="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-700 shadow-xs focus:outline-none"
          >
            <option value="comparable_asc">Sort: Lowest comparable all-in</option>
            <option value="advertised_asc">Sort: Lowest advertised</option>
            <option value="total_asc">Sort: Lowest est. total</option>
            <option value="name_asc">Sort: Marketplace name</option>
            <option value="updated_desc">Sort: Most recently updated</option>
          </select>

          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing || !comparison}
            className="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 shadow-xs transition-colors hover:bg-gray-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Expandable filters bar */}
      {showFilters && (
        <div className="mb-4 flex flex-wrap items-end gap-3 rounded-xl border border-gray-200 bg-white p-3.5 text-xs">
          <label className="flex flex-col gap-1">
            <span className="font-medium text-gray-600">Max price / ticket ($)</span>
            <input
              type="number"
              min="1"
              value={maxPriceInput}
              onChange={(e) => setMaxPriceInput(e.target.value)}
              placeholder="Any"
              className="w-28 rounded-lg border border-gray-200 px-2.5 py-1.5 text-sm tabular-nums focus:border-blue-400 focus:outline-none"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-medium text-gray-600">Section (when available)</span>
            <input
              type="text"
              value={sectionFilter}
              onChange={(e) => setSectionFilter(e.target.value)}
              placeholder="e.g. Lower, 105"
              className="w-36 rounded-lg border border-gray-200 px-2.5 py-1.5 text-sm focus:border-blue-400 focus:outline-none"
            />
          </label>
          <label className="inline-flex cursor-pointer items-center gap-1.5 pb-1.5 font-medium text-gray-700">
            <input
              type="checkbox"
              checked={allInOnly}
              onChange={(e) => setAllInOnly(e.target.checked)}
              className="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
            />
            Verified all-in prices only
          </label>
          {(maxPriceInput || sectionFilter || allInOnly) && (
            <button
              type="button"
              onClick={() => {
                setMaxPriceInput('')
                setSectionFilter('')
                setAllInOnly(false)
              }}
              className="pb-1.5 font-medium text-blue-600 hover:underline"
            >
              Reset
            </button>
          )}
        </div>
      )}

      {/* Loading skeleton */}
      {loading && !comparison && (
        <div className="space-y-3">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-20 animate-pulse rounded-2xl bg-gray-200/70" />
          ))}
        </div>
      )}

      {/* Section 1: Comparable all-in prices */}
      {comparison && (
        <section className="mb-6">
          <div className="mb-2.5 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-gray-900">
              Comparable all-in prices ({comparableRows.length})
            </h2>
            <span className="text-xs text-gray-500">Mandatory fees included · sorted lowest to highest</span>
          </div>

          <div className="overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm">
            {comparableRows.length > 0 ? (
              <div className="divide-y divide-gray-100">
                {comparableRows.map((r) => (
                  <MarketplaceRow
                    key={r.marketplace}
                    result={r}
                    quantity={quantity}
                    isCheapest={r.marketplace === comparison.cheapestComparableMarketplace}
                    expanded={!!expanded[r.marketplace]}
                    onToggleExpand={() =>
                      setExpanded((prev) => ({ ...prev, [r.marketplace]: !prev[r.marketplace] }))
                    }
                  />
                ))}
              </div>
            ) : (
              <div className="px-5 py-8 text-center text-sm text-gray-500">
                {comparison.complete
                  ? 'No comparable all-in starting prices matched your current filters.'
                  : 'Searching live marketplaces for comparable all-in prices…'}
              </div>
            )}
          </div>
        </section>
      )}

      {/* Section 2: Unverified fee / non-comparable prices */}
      {nonComparableRows.length > 0 && (
        <section className="mb-6">
          <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
            <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-gray-900">
              <AlertTriangle className="h-4 w-4 text-amber-500" />
              Unverified fee / non-comparable prices ({nonComparableRows.length})
            </h2>
            <span className="text-xs text-amber-700">
              Shown separately — mandatory fees or admission type not confirmed
            </span>
          </div>
          <div className="overflow-hidden rounded-2xl border border-amber-200/80 bg-white shadow-sm">
            <div className="divide-y divide-amber-100">
              {nonComparableRows.map((r) => (
                <MarketplaceRow
                  key={r.marketplace}
                  result={r}
                  quantity={quantity}
                  isCheapest={false}
                  expanded={!!expanded[r.marketplace]}
                  onToggleExpand={() =>
                    setExpanded((prev) => ({ ...prev, [r.marketplace]: !prev[r.marketplace] }))
                  }
                />
              ))}
            </div>
          </div>
        </section>
      )}

      {/* Section 3: Other target marketplaces (discovery-only, credentials, partner, fallback) */}
      {otherRows.length > 0 && (
        <section className="mb-8">
          <div className="mb-2.5 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-gray-900">
              Other marketplaces ({otherRows.length})
            </h2>
            <span className="text-xs text-gray-500">Direct links, discovery-only &amp; key-gated integrations</span>
          </div>
          <div className="overflow-hidden rounded-2xl border border-gray-200 bg-white">
            <div className="divide-y divide-gray-100">
              {otherRows.map((r) => (
                <MarketplaceRow
                  key={r.marketplace}
                  result={r}
                  quantity={quantity}
                  isCheapest={false}
                  expanded={false}
                  onToggleExpand={() => {}}
                />
              ))}
            </div>
          </div>
        </section>
      )}

      {/* Honest pricing disclaimer */}
      <footer className="flex items-start gap-2.5 rounded-xl border border-gray-200 bg-white/80 px-4 py-3 text-xs text-gray-600">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
        <p>
          <strong>Pricing transparency:</strong> Ticket prices and availability change rapidly and may differ before checkout. Government sales taxes and optional delivery charges are generally excluded. Public marketplace feeds shown here represent event-level starting prices rather than seat-verified inventory — always confirm ticket quantity ({quantity}), adjacent seating, and any view restrictions directly on the seller&apos;s site before buying.
        </p>
      </footer>
    </main>
  )
}

function MarketplaceRow({
  result: r,
  quantity,
  isCheapest,
  expanded,
  onToggleExpand,
}: {
  result: MarketplaceSearchResult
  quantity: number
  isCheapest: boolean
  expanded: boolean
  onToggleExpand: () => void
}) {
  const unitPrice = getUnitPriceCents(r)
  const p = r.advertisedStartingPrice
  const feeBadge = p ? feeStatusLabel(p.feeInclusionStatus) : null
  const stBadge = marketplaceStatusLabel(r.status)
  const href = safeExternalHref(r.purchaseUrl)
  const hasDeals = r.eligibleListings.length > 0
  const isChecking = r.progressState === 'queued' || r.progressState === 'searching'

  return (
    <div className={isCheapest ? 'bg-emerald-50/40' : ''}>
      <div className="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-5">
        {/* Marketplace & status */}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[15px] font-semibold text-gray-900">{r.marketplaceName}</span>
            {isCheapest && (
              <Badge tone="emerald">
                <ShieldCheck className="h-3 w-3" />
                Cheapest verified
              </Badge>
            )}
            {isChecking ? (
              <Badge tone="blue">
                <Loader2 className="h-3 w-3 animate-spin" />
                Checking…
              </Badge>
            ) : (
              unitPrice == null && <Badge tone={stBadge.tone}>{stBadge.label}</Badge>
            )}
            {feeBadge && unitPrice != null && <Badge tone={feeBadge.tone}>{feeBadge.label}</Badge>}
            {r.freshness === 'cached' && <Badge tone="slate">Cached</Badge>}
            {r.freshness === 'failed_refresh' && <Badge tone="amber">Stale cache</Badge>}
          </div>

          <p className="mt-1 text-xs text-gray-600">{r.statusMessage}</p>

          {/* Fee breakdown detail when available (e.g. Vivid Seats base + fee delta!) */}
          {p && p.basePriceCents != null && p.mandatoryFeesCents != null && p.mandatoryFeesCents > 0 && (
            <p className="mt-1 text-xs text-gray-500 tabular-nums">
              Base {formatMoney(p.basePriceCents)} + est. {formatMoney(p.mandatoryFeesCents)} mandatory fees
            </p>
          )}

          {/* Match confidence & metadata */}
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-gray-500">
            {r.matchedEvent && (
              <span>Match {Math.round(r.matchedEvent.matchingConfidence * 100)}%</span>
            )}
            {p?.ticketCount != null && <span>{p.ticketCount.toLocaleString()} tickets listed</span>}
            {r.latencyMs != null && <span>{r.latencyMs}ms</span>}
            {unitPrice != null && <span>Qty unverified</span>}
          </div>

          {r.warnings.length > 0 && (
            <p className="mt-1 text-[11px] text-amber-700">{r.warnings[0]}</p>
          )}

          {hasDeals && (
            <button
              type="button"
              onClick={onToggleExpand}
              className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-blue-600 hover:underline"
            >
              {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              {expanded ? 'Hide' : 'View'} {r.eligibleListings.length} sample deal{r.eligibleListings.length === 1 ? '' : 's'}
            </button>
          )}
        </div>

        {/* Price + Action */}
        <div className="flex items-center justify-between gap-4 sm:justify-end">
          {unitPrice != null && (
            <div className="text-left sm:text-right">
              <div className="text-xl font-bold tabular-nums text-gray-900">
                {formatMoney(unitPrice, false)}
                <span className="ml-0.5 text-xs font-normal text-gray-500">/ea</span>
              </div>
              {p?.estimatedTotalCents != null ? (
                <div className="text-xs tabular-nums text-gray-600">
                  {formatMoney(p.estimatedTotalCents)} for {quantity}
                </div>
              ) : (
                <div className="text-[11px] text-amber-700">Total excludes unverified fees</div>
              )}
              {r.isComparable && r.priceDifferenceFromCheapestCents != null && r.priceDifferenceFromCheapestCents > 0 && (
                <div className="text-[11px] font-medium tabular-nums text-gray-500">
                  +{formatMoney(r.priceDifferenceFromCheapestCents, false)} vs cheapest
                </div>
              )}
            </div>
          )}

          {href && (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold transition-colors ${
                isCheapest
                  ? 'bg-blue-600 text-white shadow-sm hover:bg-blue-700'
                  : unitPrice != null
                    ? 'border border-gray-300 bg-white text-gray-800 hover:bg-gray-50'
                    : 'border border-gray-200 bg-gray-50 text-gray-700 hover:bg-gray-100'
              }`}
            >
              {r.purchaseUrlType === 'event' ? (unitPrice != null ? 'Buy tickets' : 'View event') : 'Search site'}
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          )}
        </div>
      </div>

      {/* Expandable sample top deals drawer */}
      {expanded && hasDeals && (
        <div className="border-t border-gray-100 bg-gray-50/70 px-4 py-3 sm:px-5">
          <div className="mb-2 flex items-center justify-between text-[11px] text-gray-500">
            <span className="font-semibold uppercase tracking-wide text-gray-600">
              Sample top deals ({r.marketplaceName})
            </span>
            <span>Not guaranteed cheapest seat · quantity &amp; adjacency unverified</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[460px] text-left text-xs">
              <thead className="text-[11px] font-medium text-gray-500">
                <tr>
                  <th className="py-1.5 pr-3">Section</th>
                  <th className="py-1.5 pr-3">Row</th>
                  <th className="py-1.5 pr-3">Deal score</th>
                  <th className="py-1.5 pr-3 text-right">Per ticket</th>
                  <th className="py-1.5 pl-3 text-right">Link</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200/70">
                {r.eligibleListings.map((deal) => (
                  <tr key={deal.id}>
                    <td className="py-2 pr-3 font-medium text-gray-900">
                      {deal.section || '—'}
                      {deal.restrictions.length > 0 && (
                        <span className="ml-1.5 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                          {deal.restrictions.join(', ')}
                        </span>
                      )}
                    </td>
                    <td className="py-2 pr-3 text-gray-600">{deal.row || '—'}</td>
                    <td className="py-2 pr-3 tabular-nums text-gray-600">
                      {deal.dealScore != null ? `${deal.dealScore.toFixed(1)}/10` : '—'}
                    </td>
                    <td className="py-2 pr-3 text-right font-semibold tabular-nums text-gray-900">
                      {deal.allInPriceCents != null ? formatMoney(deal.allInPriceCents) : 'Unverified'}
                    </td>
                    <td className="py-2 pl-3 text-right">
                      {safeExternalHref(deal.purchaseUrl) && (
                        <a
                          href={safeExternalHref(deal.purchaseUrl)!}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 font-medium text-blue-600 hover:underline"
                        >
                          Open <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
