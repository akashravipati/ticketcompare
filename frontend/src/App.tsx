import { ArrowRight, Calendar, Clock, MapPin, ShieldCheck, Ticket } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Badge } from './components/Badge'
import { ComparisonPage } from './components/ComparisonPage'
import { Header } from './components/Header'
import { SearchBar } from './components/SearchBar'
import { StatusPage } from './components/StatusPage'
import { fetchFeaturedEvents, searchEvents } from './lib/api'
import { formatMoney, loadRecentSearches, saveRecentSearch } from './lib/format'
import type { CanonicalEvent, RecentSearch, SearchResponse } from './types'

const EXAMPLE_QUERIES = [
  'Purdue basketball',
  'Colts vs Browns',
  'Lakers',
  'Blue Jackets vs Capitals',
  'Cavaliers vs Hornets',
]

function parseRoute() {
  const path = window.location.pathname
  const sp = new URLSearchParams(window.location.search)
  return { path, params: sp }
}

export function App() {
  const [route, setRoute] = useState(parseRoute)
  const [quantity, setQuantity] = useState(() => {
    const q = Number(new URLSearchParams(window.location.search).get('qty'))
    return q >= 1 && q <= 8 ? q : 1
  })
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null)
  const [searchLoading, setSearchLoading] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [featured, setFeatured] = useState<CanonicalEvent[]>([])
  const [recentSearches, setRecentSearches] = useState<RecentSearch[]>(() => loadRecentSearches())

  const navigate = (to: string, replace = false) => {
    if (replace) {
      window.history.replaceState({}, '', to)
    } else {
      window.history.pushState({}, '', to)
    }
    setRoute(parseRoute())
    if (!replace) window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  useEffect(() => {
    const onPop = () => setRoute(parseRoute())
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  // Load real upcoming featured events on homepage
  useEffect(() => {
    if (route.path === '/' && featured.length === 0) {
      fetchFeaturedEvents(6)
        .then(setFeatured)
        .catch(() => setFeatured([]))
    }
  }, [route.path, featured.length])

  // Execute search when landing on /search?q=...
  const urlQuery = route.path === '/search' ? route.params.get('q') || '' : ''
  useEffect(() => {
    if (!urlQuery) return
    let cancelled = false
    setSearchLoading(true)
    setSearchError(null)
    searchEvents(urlQuery)
      .then((res) => {
        if (!cancelled) setSearchResult(res)
      })
      .catch((e) => {
        if (!cancelled) setSearchError(e instanceof Error ? e.message : 'Search failed')
      })
      .finally(() => {
        if (!cancelled) setSearchLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [urlQuery])

  const handleSearch = (query: string) => {
    saveRecentSearch(query, quantity)
    setRecentSearches(loadRecentSearches())
    navigate(`/search?q=${encodeURIComponent(query)}&qty=${quantity}`)
  }

  const handleSelectEvent = (ev: CanonicalEvent) => {
    navigate(`/compare/${encodeURIComponent(ev.id)}?qty=${quantity}&adj=1`)
  }

  const isCompare = route.path.startsWith('/compare/')
  const compareEventId = isCompare ? decodeURIComponent(route.path.slice('/compare/'.length)) : ''

  return (
    <div className="min-h-screen bg-[#f8f9fb] text-gray-900">
      <Header currentPath={route.path} onNavigate={navigate} />

      {route.path === '/status' ? (
        <StatusPage />
      ) : isCompare ? (
        <ComparisonPage
          eventId={compareEventId}
          initialQuantity={Number(route.params.get('qty')) >= 1 && Number(route.params.get('qty')) <= 8 ? Number(route.params.get('qty')) : quantity}
          initialAdjacent={route.params.get('adj') !== '0'}
          onBack={() => {
            if (urlQuery || searchResult?.query) {
              navigate(`/search?q=${encodeURIComponent(searchResult?.query || '')}&qty=${quantity}`)
            } else {
              navigate('/')
            }
          }}
          onUpdateUrlParams={(qty, adj) => {
            setQuantity(qty)
            const next = `/compare/${encodeURIComponent(compareEventId)}?qty=${qty}&adj=${adj ? '1' : '0'}`
            if (window.location.pathname + window.location.search !== next) {
              window.history.replaceState({}, '', next)
            }
          }}
        />
      ) : route.path === '/search' ? (
        <main className="mx-auto max-w-5xl px-4 py-6 sm:px-6 sm:py-8">
          <div className="mb-6">
            <SearchBar
              key={urlQuery}
              initialQuery={urlQuery}
              quantity={quantity}
              onQuantityChange={setQuantity}
              onSubmit={handleSearch}
              loading={searchLoading}
              compact
            />
            {searchResult && !searchLoading && (
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-gray-500">
                <span>
                  {searchResult.total} upcoming game{searchResult.total === 1 ? '' : 's'} · {searchResult.latencyMs}ms
                </span>
                {searchResult.parsed.teams.map((t) => (
                  <Badge key={t} tone="blue">
                    {t}
                  </Badge>
                ))}
                {searchResult.parsed.dateStart && (
                  <Badge tone="slate">
                    {searchResult.parsed.dateStart}
                    {searchResult.parsed.dateEnd && searchResult.parsed.dateEnd !== searchResult.parsed.dateStart
                      ? ` → ${searchResult.parsed.dateEnd}`
                      : ''}
                  </Badge>
                )}
                {searchResult.parsed.homeOnly && <Badge tone="slate">Home games</Badge>}
                {searchResult.parsed.awayOnly && <Badge tone="slate">Away games</Badge>}
              </div>
            )}
          </div>

          {searchError && (
            <div className="rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
              {searchError}
            </div>
          )}

          {searchLoading ? (
            <div className="space-y-3">
              {[1, 2, 3, 4].map((i) => (
                <div key={i} className="h-24 animate-pulse rounded-2xl bg-gray-200/70" />
              ))}
            </div>
          ) : searchResult && searchResult.events.length > 0 ? (
            <div>
              <h1 className="mb-3 text-sm font-semibold text-gray-700">
                Select the game you want to compare
              </h1>
              <div className="space-y-2.5">
                {searchResult.events.map((ev) => (
                  <EventCard key={ev.id} event={ev} onSelect={() => handleSelectEvent(ev)} />
                ))}
              </div>
            </div>
          ) : searchResult ? (
            <div className="rounded-2xl border border-gray-200 bg-white p-10 text-center">
              <Ticket className="mx-auto h-8 w-8 text-gray-300" />
              <h2 className="mt-3 text-base font-semibold text-gray-900">No matching upcoming games found</h2>
              <p className="mt-1 text-sm text-gray-500">
                Try a team name (e.g., “Purdue basketball”), matchup (“Colts vs Browns”), or league.
              </p>
              <div className="mt-4 flex flex-wrap justify-center gap-2">
                {EXAMPLE_QUERIES.slice(0, 4).map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => handleSearch(q)}
                    className="rounded-full border border-gray-200 bg-gray-50 px-3 py-1 text-xs font-medium text-gray-700 hover:bg-gray-100"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </main>
      ) : (
        /* Homepage */
        <main className="mx-auto max-w-5xl px-4 pb-16 pt-12 sm:px-6 sm:pt-20">
          <div className="mx-auto max-w-2xl text-center">
            <h1 className="text-3xl font-semibold tracking-tight text-gray-900 sm:text-5xl">
              Compare real ticket prices across marketplaces
            </h1>
            <p className="mt-4 text-base text-gray-600 sm:text-lg">
              Find the cheapest verified sporting event ticket right now — with mandatory fees clearly separated and zero guesswork.
            </p>
          </div>

          <div className="mx-auto mt-8 max-w-3xl">
            <SearchBar
              quantity={quantity}
              onQuantityChange={setQuantity}
              onSubmit={handleSearch}
              autoFocus
            />

            {/* Example chips */}
            <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
              {EXAMPLE_QUERIES.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => handleSearch(q)}
                  className="rounded-full border border-gray-200 bg-white px-3.5 py-1.5 text-xs font-medium text-gray-700 shadow-2xs transition-colors hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>

          {/* Recent searches */}
          {recentSearches.length > 0 && (
            <section className="mx-auto mt-10 max-w-3xl">
              <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-gray-500">
                <Clock className="h-3.5 w-3.5" />
                Recent searches
              </div>
              <div className="flex flex-wrap gap-2">
                {recentSearches.map((item) => (
                  <button
                    key={item.query}
                    type="button"
                    onClick={() => {
                      setQuantity(item.quantity)
                      navigate(`/search?q=${encodeURIComponent(item.query)}&qty=${item.quantity}`)
                    }}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs text-gray-700 hover:bg-gray-50"
                  >
                    <span className="font-medium">{item.query}</span>
                    <span className="text-gray-400">· {item.quantity}</span>
                  </button>
                ))}
              </div>
            </section>
          )}

          {/* Real upcoming games */}
          {featured.length > 0 && (
            <section className="mt-14">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-base font-semibold text-gray-900">Upcoming games</h2>
                <span className="text-xs text-gray-500">Live schedules across NBA, NHL, NFL &amp; NCAA</span>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {featured.map((ev) => {
                  const vs = ev.marketplaceMappings.vividseats
                  return (
                    <button
                      key={ev.id}
                      type="button"
                      onClick={() => handleSelectEvent(ev)}
                      className="group flex flex-col justify-between rounded-2xl border border-gray-200 bg-white p-4 text-left shadow-xs transition-all hover:border-blue-300 hover:shadow-md"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <Badge tone="blue">{ev.league}</Badge>
                          {vs?.rawStartingPriceCents != null && (
                            <span className="text-xs font-semibold tabular-nums text-emerald-700">
                              from {formatMoney(vs.rawStartingPriceCents, false)}
                            </span>
                          )}
                        </div>
                        <div className="mt-2.5 text-[15px] font-semibold leading-snug text-gray-900 group-hover:text-blue-700">
                          {ev.name}
                        </div>
                      </div>
                      <div className="mt-3 space-y-1 text-xs text-gray-500">
                        <div className="flex items-center gap-1.5">
                          <Calendar className="h-3.5 w-3.5 shrink-0 text-gray-400" />
                          <span>
                            {ev.localDateDisplay}
                            {ev.localTimeDisplay ? ` · ${ev.localTimeDisplay}` : ''}
                          </span>
                        </div>
                        <div className="flex items-center gap-1.5 truncate">
                          <MapPin className="h-3.5 w-3.5 shrink-0 text-gray-400" />
                          <span className="truncate">
                            {ev.venue}
                            {ev.city ? `, ${ev.city}` : ''}
                          </span>
                        </div>
                      </div>
                    </button>
                  )
                })}
              </div>
            </section>
          )}

          {/* Coverage transparency strip */}
          <section className="mt-14 rounded-2xl border border-gray-200 bg-white p-5 sm:p-6">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-start gap-3">
                <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600" />
                <div>
                  <h3 className="text-sm font-semibold text-gray-900">
                    Transparent live coverage
                  </h3>
                  <p className="mt-0.5 text-xs text-gray-600">
                    Live all-in starting prices from <strong>Vivid Seats</strong> &amp; <strong>TickPick</strong>, separate unverified-fee pricing from <strong>TicketSmarter</strong>, verified event links from <strong>Gametime</strong>, and ready-to-enable adapters for <strong>SeatGeek</strong>, <strong>Ticketmaster</strong>, <strong>StubHub</strong>, and <strong>Viagogo</strong>.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => navigate('/status')}
                className="inline-flex shrink-0 items-center gap-1 text-xs font-semibold text-blue-600 hover:underline"
              >
                View status matrix <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </section>
        </main>
      )}
    </div>
  )
}

function EventCard({ event: ev, onSelect }: { event: CanonicalEvent; onSelect: () => void }) {
  const vs = ev.marketplaceMappings.vividseats
  return (
    <button
      type="button"
      onClick={onSelect}
      className="group flex w-full flex-col gap-3 rounded-2xl border border-gray-200 bg-white p-4 text-left shadow-2xs transition-all hover:border-blue-300 hover:shadow-sm sm:flex-row sm:items-center sm:justify-between sm:p-5"
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="blue">{ev.league}</Badge>
          {ev.postseason && <Badge tone="amber">Postseason</Badge>}
          {ev.neutralSite && <Badge tone="slate">Neutral site</Badge>}
          <span className="text-xs capitalize text-gray-400">{ev.status.replace('_', ' ')}</span>
        </div>
        <div className="mt-1.5 text-base font-semibold text-gray-900 group-hover:text-blue-700 sm:text-lg">
          {ev.name}
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-600 sm:text-sm">
          <span className="inline-flex items-center gap-1.5">
            <Calendar className="h-3.5 w-3.5 text-gray-400" />
            {ev.localDateDisplay}
            {ev.localTimeDisplay ? ` · ${ev.localTimeDisplay}` : ''}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <MapPin className="h-3.5 w-3.5 text-gray-400" />
            {ev.venue}
            {ev.city ? `, ${ev.city}${ev.state ? `, ${ev.state}` : ''}` : ''}
          </span>
        </div>
      </div>

      <div className="flex shrink-0 items-center justify-between gap-4 sm:flex-col sm:items-end">
        {vs?.rawStartingPriceCents != null ? (
          <div className="text-right">
            <div className="text-[11px] font-medium uppercase tracking-wide text-emerald-700">
              Live starting
            </div>
            <div className="text-lg font-bold tabular-nums text-gray-900">
              {formatMoney(vs.rawStartingPriceCents, false)}
            </div>
          </div>
        ) : (
          <span className="text-xs font-medium text-gray-500">Compare prices</span>
        )}
        <span className="inline-flex items-center gap-1 text-xs font-semibold text-blue-600 group-hover:translate-x-0.5 transition-transform">
          Compare <ArrowRight className="h-3.5 w-3.5" />
        </span>
      </div>
    </button>
  )
}
