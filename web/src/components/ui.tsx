import type { ButtonHTMLAttributes, ReactNode } from 'react'
import { STATE_LABEL, STATE_TONE, type Tone } from '../lib/actions'
import type { RunState } from '../lib/types'

export const cx = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' ')

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger'
const VARIANT: Record<Variant, string> = {
  primary: 'bg-accent text-white hover:opacity-90 dark:text-[#101114]',
  secondary: 'border border-line bg-surface text-ink hover:bg-panel',
  ghost: 'text-muted hover:bg-panel hover:text-ink',
  danger: 'border border-bad/40 text-bad hover:bg-bad/10',
}

export function Button({ variant = 'secondary', className, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      type="button"
      {...rest}
      className={cx(
        'inline-flex items-center justify-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-45',
        VARIANT[variant],
        className,
      )}
    />
  )
}

const TONE: Record<Tone, string> = {
  neutral: 'bg-panel text-muted',
  live: 'bg-ok/12 text-ok',
  warn: 'bg-warn/14 text-warn',
  bad: 'bg-bad/12 text-bad',
  done: 'bg-accent-soft text-accent',
}

export function Pill({ tone = 'neutral', children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={cx('inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium', TONE[tone])}>
      {children}
    </span>
  )
}

export function StatePill({ state }: { state: RunState }) {
  const tone = STATE_TONE[state]
  return (
    <Pill tone={tone}>
      {tone === 'live' && <span className="live-dot h-1.5 w-1.5 rounded-full bg-current" aria-hidden />}
      {STATE_LABEL[state]}
    </Pill>
  )
}

export function Chip({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span title={title} className="inline-flex items-center rounded-md border border-line px-1.5 py-0.5 text-[11px] leading-none text-muted">
      {children}
    </span>
  )
}

export function Icon({ d, className = 'h-4 w-4' }: { d: string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d={d} />
    </svg>
  )
}

export const PATHS = {
  plus: 'M12 5v14M5 12h14',
  sidebar: 'M4 5h16v14H4zM9 5v14',
  sun: 'M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z',
  moon: 'M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z',
  panel: 'M4 5h16v14H4zM15 5v14',
  pause: 'M8 5v14M16 5v14',
  play: 'M7 4.5v15l12-7.5z',
  stop: 'M6 6h12v12H6z',
  flag: 'M5 21V4M5 4h11l-2 4 2 4H5',
  copy: 'M9 9h10v11H9zM5 15V4h10',
  download: 'M12 4v11M7 11l5 5 5-5M5 20h14',
  chevron: 'M9 6l6 6-6 6',
  lock: 'M6 11h12v9H6zM8 11V8a4 4 0 0 1 8 0v3',
  alert: 'M12 4 3 20h18zM12 10v4M12 17v.5',
  check: 'M5 12.5l4.5 4.5L19 7',
  x: 'M6 6l12 12M18 6 6 18',
}

export function Spinner() {
  return <span className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" aria-hidden />
}
