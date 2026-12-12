import { useCallback, useEffect, useState } from 'react'
import { NewSession } from './components/NewSession'
import { SessionView } from './components/SessionView'
import { Sidebar } from './components/Sidebar'
import { SignedOut, Unreachable } from './components/AuthGate'
import { Button, Icon, PATHS } from './components/ui'
import { useOptions, useSessionList } from './hooks/useData'
import { ApiError, api, loadSession, onUnauthorized, resetAuth } from './lib/api'
import { hrefFor, useRoute } from './lib/route'
import { useTheme } from './lib/theme'

type Auth = 'checking' | 'ok' | 'signed_out' | 'expired' | 'unreachable'

function flag(key: string, fallback: boolean): boolean {
  try {
    const v = localStorage.getItem(key)
    return v === null ? fallback : v === '1'
  } catch {
    return fallback
  }
}
function remember(key: string, value: boolean) {
  try { localStorage.setItem(key, value ? '1' : '0') } catch { /* optional preference */ }
}

function Shell({ onSignedOut }: { onSignedOut: () => void }) {
  const route = useRoute()
  const { sessions, failed, refresh } = useSessionList()
  const { options, error } = useOptions()
  const { dark, toggle } = useTheme()
  const [collapsed, setCollapsed] = useState(() => flag('duet.sidebar.collapsed', window.innerWidth < 768))
  const [panel, setPanel] = useState(() => flag('duet.details.open', false))
  const setSidebar = (value: boolean) => { setCollapsed(value); remember('duet.sidebar.collapsed', value) }
  const setDetails = (value: boolean) => { setPanel(value); remember('duet.details.open', value) }

  // On a phone, opening a session should reveal the conversation, not leave the history covering it.
  useEffect(() => { if (window.innerWidth < 768 && route.name !== 'home') setCollapsed(true) }, [route])

  return (
    <div className="flex h-full">
      <Sidebar sessions={sessions} failed={failed} route={route} collapsed={collapsed} onToggle={() => setSidebar(!collapsed)} />
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex h-11 shrink-0 items-center justify-between border-b border-line px-3">
          <div>
            {collapsed && (
              <Button variant="ghost" aria-label="Open history" onClick={() => setSidebar(false)}><Icon d={PATHS.sidebar} /></Button>
            )}
          </div>
          <div className="flex items-center gap-1">
            <Button variant="ghost" onClick={toggle} aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'} title={dark ? 'Light theme' : 'Dark theme'}>
              <Icon d={dark ? PATHS.sun : PATHS.moon} />
            </Button>
            <Button variant="ghost" onClick={() => { void api.logout().finally(() => { resetAuth(); onSignedOut() }) }}>Sign out</Button>
          </div>
        </div>
        <main className="flex min-h-0 flex-1 flex-col">
          {route.name === 'session' ? (
            <SessionView key={route.id} id={route.id} onChanged={refresh} onUnauthorized={() => undefined} panelOpen={panel} onPanel={setDetails} />
          ) : route.name === 'new' ? (
            <div className="min-h-0 flex-1 overflow-y-auto">
              {options ? <NewSession options={options} onCreated={refresh} />
                : <p className="p-8 text-sm text-muted" role={error ? 'alert' : 'status'}>{error ?? 'Loading options…'}</p>}
            </div>
          ) : (
            <Home count={sessions?.length ?? null} latest={sessions?.[0]?.id ?? null} />
          )}
        </main>
      </div>
    </div>
  )
}

function Home({ count, latest }: { count: number | null; latest: string | null }) {
  return (
    <div className="grid flex-1 place-items-center p-6">
      <div className="max-w-md text-center">
        <h1 className="text-2xl font-semibold tracking-tight">Two agents, one plan</h1>
        <p className="mt-2 text-sm text-muted">Pose a question and watch two AI agents propose, critique and revise a plan together, with disagreements kept visible rather than smoothed over.</p>
        <div className="mt-5 flex justify-center gap-2">
          <a href={hrefFor({ name: 'new' })}><Button variant="primary" tabIndex={-1}><Icon d={PATHS.plus} />New session</Button></a>
          {latest && <a href={hrefFor({ name: 'session', id: latest })}><Button tabIndex={-1}>Open the latest</Button></a>}
        </div>
        {count === 0 && <p className="mt-4 text-xs text-faint">No sessions yet.</p>}
      </div>
    </div>
  )
}

export default function App() {
  const [auth, setAuth] = useState<Auth>('checking')
  const check = useCallback(async () => {
    setAuth('checking')
    try {
      await loadSession()
      setAuth('ok')
    } catch (error) {
      setAuth(error instanceof ApiError && error.status === 401 ? 'signed_out' : 'unreachable')
    }
  }, [])
  useEffect(() => {
    onUnauthorized(() => setAuth((a) => (a === 'ok' ? 'expired' : a)))
    void check()
    return () => onUnauthorized(null)
  }, [check])

  if (auth === 'checking') return <div className="grid h-full place-items-center text-sm text-muted" role="status">Loading…</div>
  if (auth === 'signed_out' || auth === 'expired') return <SignedOut expired={auth === 'expired'} onRetry={() => void check()} />
  if (auth === 'unreachable') return <Unreachable onRetry={() => void check()} />
  return <Shell onSignedOut={() => setAuth('signed_out')} />
}

