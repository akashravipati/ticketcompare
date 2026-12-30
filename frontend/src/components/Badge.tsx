import type { ReactNode } from 'react'

type Tone = 'emerald' | 'blue' | 'amber' | 'slate' | 'red'

const TONE_CLASSES: Record<Tone, string> = {
  emerald: 'bg-emerald-50 text-emerald-800 ring-1 ring-inset ring-emerald-200',
  blue: 'bg-blue-50 text-blue-800 ring-1 ring-inset ring-blue-200',
  amber: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200',
  slate: 'bg-gray-100 text-gray-700 ring-1 ring-inset ring-gray-200',
  red: 'bg-red-50 text-red-700 ring-1 ring-inset ring-red-200',
}

export function Badge({
  tone = 'slate',
  children,
  className = '',
}: {
  tone?: Tone
  children: ReactNode
  className?: string
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ${TONE_CLASSES[tone]} ${className}`}
    >
      {children}
    </span>
  )
}
