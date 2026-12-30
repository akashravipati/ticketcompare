import { Activity, Ticket } from 'lucide-react'

interface HeaderProps {
  currentPath: string
  onNavigate: (path: string) => void
}

export function Header({ currentPath, onNavigate }: HeaderProps) {
  const isStatus = currentPath === '/status'
  return (
    <header className="sticky top-0 z-30 border-b border-gray-200/80 bg-white/90 backdrop-blur-md">
      <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
        <button
          type="button"
          onClick={() => onNavigate('/')}
          className="group flex items-center gap-2.5 text-left focus:outline-none"
        >
          <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm transition-transform group-hover:scale-[1.03]">
            <Ticket className="h-5 w-5" />
          </span>
          <div>
            <span className="block text-[17px] font-semibold tracking-tight text-gray-900">
              TicketCompare
            </span>
          </div>
        </button>

        <nav className="flex items-center gap-1 sm:gap-2" aria-label="Primary">
          <button
            type="button"
            onClick={() => onNavigate('/')}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
              !isStatus
                ? 'bg-blue-50 text-blue-700'
                : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900'
            }`}
          >
            Search
          </button>
          <button
            type="button"
            onClick={() => onNavigate('/status')}
            className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
              isStatus
                ? 'bg-blue-50 text-blue-700'
                : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900'
            }`}
          >
            <Activity className="h-4 w-4" />
            <span>Integrations</span>
          </button>
        </nav>
      </div>
    </header>
  )
}
