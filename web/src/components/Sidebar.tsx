import { relativeTime, shorten, fullTime } from '../lib/format'
import type { Route } from '../lib/route'
import { hrefFor } from '../lib/route'
import type { SessionSummary } from '../lib/types'
import { Button, Icon, PATHS, Pill, StatePill, cx } from './ui'

interface Props {
  sessions: SessionSummary[] | null
  failed: boolean
  route: Route
  collapsed: boolean
  onToggle: () => void
}

export function Sidebar({ sessions, failed, route, collapsed, onToggle }: Props) {
  const current = route.name === 'session' ? route.id : null
  return (
    <>
      {/* On small screens the open sidebar floats above the page; tapping outside closes it. */}
      {!collapsed && <button type="button" aria-label="Close history" className="fixed inset-0 z-20 bg-black/30 md:hidden" onClick={onToggle} />}
      <nav
        aria-label="Session history"
        className={cx(
          'z-30 flex w-72 shrink-0 flex-col border-r border-line bg-panel transition-transform',
          'fixed inset-y-0 left-0 md:static',
          collapsed ? '-translate-x-full md:hidden' : 'translate-x-0',
        )}
      >
        <div className="flex items-center justify-between gap-2 px-3 py-3">
          <a href={hrefFor({ name: 'home' })} className="flex items-center gap-2 px-1 text-[15px] font-semibold tracking-tight">
            <span className="grid h-7 w-7 place-items-center rounded-lg bg-accent text-white dark:text-[#101114]" aria-hidden>
              <svg viewBox="0 0 32 32" className="h-5 w-5"><circle cx="12" cy="16" r="5" fill="currentColor" /><circle cx="20" cy="16" r="5" fill="currentColor" fillOpacity=".55" /></svg>
            </span>
            duet
          </a>
          <button type="button" onClick={onToggle} aria-label="Collapse history" className="rounded-lg p-2 text-muted hover:bg-bg hover:text-ink"><Icon d={PATHS.sidebar} /></button>
        </div>
        <div className="px-3 pb-2">
          <a href={hrefFor({ name: 'new' })} className="block">
            <Button variant="secondary" className="w-full justify-start" tabIndex={-1}><Icon d={PATHS.plus} />New session</Button>
          </a>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
          {sessions === null && !failed && <p className="px-3 py-2 text-sm text-faint">Loading…</p>}
          {failed && sessions === null && <p role="alert" className="px-3 py-2 text-sm text-bad">Could not load your sessions.</p>}
          {sessions?.length === 0 && <p className="px-3 py-2 text-sm text-faint">No sessions yet. Start one to see it here.</p>}
          <ul className="space-y-0.5">
            {sessions?.map((s) => (
              <li key={s.id}>
                <a
                  href={hrefFor({ name: 'session', id: s.id })}
                  aria-current={s.id === current ? 'page' : undefined}
                  className={cx('block rounded-xl px-3 py-2.5 transition hover:bg-bg', s.id === current && 'bg-bg shadow-sm ring-1 ring-line')}
                >
                  <span className="line-clamp-2 text-sm leading-snug">{shorten(s.topic, 90)}</span>
                  <span className="mt-1.5 flex flex-wrap items-center gap-1.5">
                    <StatePill state={s.run_state} />
                    {!s.controllable && <Pill title="Made with the command line; you can read it here but not run it">CLI · read-only</Pill>}
                    {s.unresolved > 0 && <Pill tone="warn" title="Open disagreements or questions">{s.unresolved} open</Pill>}
                    <time dateTime={s.created} title={fullTime(s.created)} className="text-xs text-faint">{relativeTime(s.created)}</time>
                  </span>
                </a>
              </li>
            ))}
          </ul>
        </div>
      </nav>
    </>
  )
}
