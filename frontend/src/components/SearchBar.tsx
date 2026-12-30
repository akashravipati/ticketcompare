import { Search, Users } from 'lucide-react'
import { useState, type FormEvent } from 'react'

interface SearchBarProps {
  initialQuery?: string
  quantity: number
  onQuantityChange: (q: number) => void
  onSubmit: (query: string) => void
  loading?: boolean
  compact?: boolean
  autoFocus?: boolean
}

export function SearchBar({
  initialQuery = '',
  quantity,
  onQuantityChange,
  onSubmit,
  loading = false,
  compact = false,
  autoFocus = false,
}: SearchBarProps) {
  const [value, setValue] = useState(initialQuery)

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    const trimmed = value.trim()
    if (!trimmed) return
    onSubmit(trimmed)
  }

  return (
    <form
      onSubmit={handleSubmit}
      className={`w-full rounded-2xl border border-gray-200 bg-white shadow-sm transition-shadow focus-within:border-blue-400 focus-within:ring-4 focus-within:ring-blue-50 ${
        compact ? 'p-1.5' : 'p-2 sm:p-2.5 shadow-md shadow-gray-200/50'
      }`}
    >
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative flex flex-1 items-center">
          <Search className="pointer-events-none ml-3 h-5 w-5 shrink-0 text-gray-400" />
          <input
            type="text"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Try “Purdue basketball”, “Colts vs Browns”, or “Lakers”…"
            aria-label="Search sporting events"
            autoFocus={autoFocus}
            className="w-full bg-transparent px-3 py-2.5 text-[15px] text-gray-900 placeholder:text-gray-400 focus:outline-none sm:text-base"
          />
        </div>

        <div className="flex items-center gap-2 border-t border-gray-100 pt-2 sm:border-l sm:border-t-0 sm:pl-2.5 sm:pt-0">
          <label className="flex items-center gap-1.5 rounded-xl bg-gray-50 px-2.5 py-2 text-sm text-gray-700 ring-1 ring-inset ring-gray-200">
            <Users className="h-4 w-4 text-gray-500" />
            <span className="sr-only">Ticket quantity</span>
            <select
              value={quantity}
              onChange={(e) => onQuantityChange(Number(e.target.value))}
              className="bg-transparent font-medium text-gray-900 focus:outline-none"
            >
              {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
                <option key={n} value={n}>
                  {n} {n === 1 ? 'ticket' : 'tickets'}
                </option>
              ))}
            </select>
          </label>

          <button
            type="submit"
            disabled={loading || !value.trim()}
            className="flex-1 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-gray-100 disabled:text-gray-400 disabled:shadow-none sm:flex-none"
          >
            {loading ? 'Searching…' : 'Search'}
          </button>
        </div>
      </div>
    </form>
  )
}
