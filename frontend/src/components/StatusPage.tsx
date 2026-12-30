import { CheckCircle2, ExternalLink, KeyRound, Minus, RefreshCw, ShieldAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import { fetchMarketplaceStatus } from '../lib/api'
import { formatRelativeTime, marketplaceStatusLabel } from '../lib/format'
import type { ProviderHealth } from '../types'
import { Badge } from './Badge'

export function StatusPage() {
  const [providers, setProviders] = useState<ProviderHealth[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await fetchMarketplaceStatus()
      setProviders(data)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load marketplace status')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const liveCount = providers.filter(
    (p) => p.currentStatus === 'event_starting_prices' || p.currentStatus === 'verified_live_listings',
  ).length
  const discoveryCount = providers.filter((p) => p.currentStatus === 'event_discovery_only').length
  const credsCount = providers.filter(
    (p) => p.currentStatus === 'credentials_required' || p.currentStatus === 'partner_approval_required',
  ).length

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-gray-900">
            Marketplace Integrations
          </h1>
          <p className="mt-1 text-sm text-gray-600">
            Live transparency into data acquisition methods, fee verification, credentials, and runtime health.
          </p>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="inline-flex items-center gap-1.5 self-start rounded-lg border border-gray-200 bg-white px-3.5 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-60"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      <div className="mb-6 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-gray-200 bg-white p-4">
          <div className="text-xs font-medium uppercase tracking-wide text-gray-500">
            Active live pricing
          </div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-emerald-700">{liveCount}</div>
          <div className="mt-0.5 text-xs text-gray-500">Zero-credential public structured data</div>
        </div>
        <div className="rounded-xl border border-gray-200 bg-white p-4">
          <div className="text-xs font-medium uppercase tracking-wide text-gray-500">
            Event discovery only
          </div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-blue-700">{discoveryCount}</div>
          <div className="mt-0.5 text-xs text-gray-500">Verified event URLs without pricing</div>
        </div>
        <div className="rounded-xl border border-gray-200 bg-white p-4">
          <div className="text-xs font-medium uppercase tracking-wide text-gray-500">
            Key / partner required
          </div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-gray-900">{credsCount}</div>
          <div className="mt-0.5 text-xs text-gray-500">Adapters ready; configure via .env</div>
        </div>
      </div>

      {error && (
        <div className="mb-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          {error}
        </div>
      )}

      <div className="overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[820px] divide-y divide-gray-200 text-left text-sm">
            <thead className="bg-gray-50/80 text-xs font-semibold uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3">Marketplace</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Auth / Env</th>
                <th className="px-4 py-3">Capabilities</th>
                <th className="px-4 py-3">Avg latency</th>
                <th className="px-4 py-3">Requests / Err</th>
                <th className="px-4 py-3">Last success</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {providers.map((p) => {
                const st = marketplaceStatusLabel(p.currentStatus)
                return (
                  <tr key={p.id} className="align-top hover:bg-gray-50/60">
                    <td className="px-4 py-3.5">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-gray-900">{p.name}</span>
                        <span className="text-[11px] font-medium text-gray-400">T{p.tier}</span>
                      </div>
                      <p className="mt-1 max-w-xs text-xs text-gray-500">{p.feePolicy}</p>
                      {p.docsUrl && (
                        <a
                          href={p.docsUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-blue-600 hover:underline"
                        >
                          API Docs <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      <Badge tone={st.tone}>{st.label}</Badge>
                    </td>
                    <td className="px-4 py-3.5 text-xs text-gray-600">
                      {p.requiredEnvVars.length > 0 ? (
                        <div className="space-y-1">
                          <div className="flex items-center gap-1 font-medium text-gray-800">
                            <KeyRound className="h-3.5 w-3.5 text-gray-400" />
                            {p.configured ? 'Configured' : 'Not set'}
                          </div>
                          {p.requiredEnvVars.map((ev) => (
                            <code key={ev} className="block rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[11px]">
                              {ev}
                            </code>
                          ))}
                        </div>
                      ) : (
                        <span className="text-gray-500">
                          {p.authType === 'none' ? 'None required' : 'Enterprise / closed'}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      <div className="flex flex-col gap-1 text-xs">
                        <CapRow ok={p.capabilities.eventDiscovery} label="Event discovery" />
                        <CapRow ok={p.capabilities.eventLevelPricing} label="Starting price" />
                        <CapRow ok={p.capabilities.mandatoryFeeInclusion} label="All-in fees verified" />
                        <CapRow ok={p.capabilities.ticketQuantityVerification} label="Quantity/split rules" />
                        <CapRow ok={p.capabilities.sampleTopDeals} label="Sample top deals" />
                      </div>
                    </td>
                    <td className="px-4 py-3.5 tabular-nums text-gray-700">
                      {p.avgLatencyMs != null ? `${Math.round(p.avgLatencyMs)} ms` : '—'}
                    </td>
                    <td className="px-4 py-3.5 tabular-nums">
                      <span className="text-gray-800">{p.requestCount}</span>
                      {p.errorCount > 0 && (
                        <span className="ml-1 inline-flex items-center gap-0.5 text-xs text-red-600">
                          <ShieldAlert className="h-3 w-3" />
                          {p.errorCount}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3.5 text-xs text-gray-600">
                      {formatRelativeTime(p.lastSuccessAt)}
                      {p.lastError && (
                        <div className="mt-1 max-w-[180px] truncate text-[11px] text-red-600" title={p.lastError}>
                          {p.lastError}
                        </div>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      <p className="mt-4 text-xs text-gray-500">
        To activate SeatGeek or Ticketmaster integrations, copy <code>.env.example</code> to <code>.env</code>, add your free developer keys, and restart TicketCompare.
      </p>
    </main>
  )
}

function CapRow({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span className={`inline-flex items-center gap-1 ${ok ? 'text-emerald-700' : 'text-gray-400'}`}>
      {ok ? <CheckCircle2 className="h-3.5 w-3.5 shrink-0" /> : <Minus className="h-3.5 w-3.5 shrink-0" />}
      {label}
    </span>
  )
}
