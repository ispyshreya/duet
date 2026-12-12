import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { onUnauthorized, resetAuth } from '../lib/api'
import type { RunState } from '../lib/types'
import { FakeEventSource, ID, ID2, detail, installEventSource, installFetch, options, proposalMessage, summary, type Call, type Handler } from './fakes'

/** A tiny backend: a session whose lifecycle the test drives by changing `current`. */
function backend(initial: Partial<ReturnType<typeof detail>> = {}, extra: Handler = () => undefined) {
  const state = { detail: detail(initial), consent: false, messages: [proposalMessage()], deliverable: '# Plan\n\nKeep **unresolved** disagreements.', acted: [] as string[] }
  const calls = installFetch((method, path, body) => {
    const custom = extra(method, path, body)
    if (custom) return custom
    if (path === '/api/auth/session') return [200, { csrf_token: 'csrf1', max_active_sessions: 1 }]
    if (path === '/api/sessions' && method === 'GET') return [200, { sessions: [state.detail, summary({ id: ID2, topic: 'Shopping cart', controllable: false, run_state: 'finalized', status: 'finalized' })] }]
    if (path === '/api/options') return [200, options()]
    if (path.startsWith('/api/providers/')) return [200, { configured: true, ok: true, kind: null, message: 'signed in' }]
    if (path === `/api/sessions/${ID}` && method === 'GET') return [200, state.detail]
    if (path === `/api/sessions/${ID}/messages`) return [200, { messages: state.messages, count: state.messages.length }]
    if (path === `/api/sessions/${ID}/deliverable`) return [200, { markdown: state.deliverable }]
    if (path === `/api/sessions/${ID}/consent` && method === 'GET') return [200, { required: state.consent, repo: null, warning: state.consent ? 'WARNING: permission change' : null }]
    if (path === `/api/sessions/${ID}/consent` && method === 'POST') { state.consent = false; return [200, { required: false, repo: null, warning: null }] }
    const act = new RegExp(`^/api/sessions/${ID}/(start|pause|resume|stop|finalize)$`).exec(path)
    if (act && method === 'POST') { state.acted.push(act[1]); return [200, summary()] }
    return undefined
  })
  return { state, calls }
}

const push = (d: ReturnType<typeof detail>, type: 'snapshot' | 'update' = 'update') => act(() => FakeEventSource.last.emit(type, d))
const posts = (calls: Call[]) => calls.filter((c) => c.method === 'POST').map((c) => c.path.split('/').pop())

beforeEach(() => { installEventSource(); resetAuth() })
afterEach(() => { vi.unstubAllGlobals(); onUnauthorized(null) })

async function open(initial: Parameters<typeof backend>[0] = {}, extra?: Handler) {
  const b = backend(initial, extra)
  window.location.hash = `#/s/${ID}`
  render(<App />)
  await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
  push(b.state.detail, 'snapshot')
  return b
}

describe('signing in', () => {
  it('shows the sign-in screen, without internals, when there is no session', async () => {
    installFetch(() => [401, { detail: 'sign in with the link the launcher printed' }])
    render(<App />)
    expect(await screen.findByText('Sign in to duet')).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/csrf|cookie|127\.0\.0\.1/i)
    expect(screen.queryByRole('navigation')).toBeNull()
  })
  it('offers a retry that succeeds once the person has signed in', async () => {
    let signedIn = false
    installFetch((_m, p) => {
      if (p === '/api/auth/session') return signedIn ? [200, { csrf_token: 't', max_active_sessions: 1 }] : [401, {}]
      if (p === '/api/sessions') return [200, { sessions: [] }]
      if (p === '/api/options') return [200, options()]
      return undefined
    })
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /check again/ }))
    expect(screen.getByText('Sign in to duet')).toBeInTheDocument()
    signedIn = true
    await userEvent.click(screen.getByRole('button', { name: /check again/ }))
    expect(await screen.findByRole('navigation', { name: 'Session history' })).toBeInTheDocument()
  })
  it('says so plainly when the backend is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('failed') }))
    render(<App />)
    expect(await screen.findByText(/Can't reach the duet backend/)).toBeInTheDocument()
  })
  it('an expired sign-in mid-session replaces the app with the expired screen', async () => {
    const { state } = await open()
    state.detail = detail()
    installFetch((_m, p) => (p === '/api/auth/session' ? [200, { csrf_token: 'x', max_active_sessions: 1 }] : [401, { detail: 'x' }]))
    await userEvent.click(await screen.findByRole('button', { name: /Start discussion/ }))
    expect(await screen.findByText('Your session has ended')).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).toBeNull()
  })
  it('keeps no secrets in browser storage', async () => {
    await open()
    await screen.findByRole('button', { name: /Start discussion/ })
    const stored = JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage })
    expect(stored).not.toMatch(/csrf|token|session=|cookie/i)
    expect(Object.keys(localStorage).every((k) => k.startsWith('duet.'))).toBe(true)
  })
  it('signing out returns to the sign-in screen', async () => {
    const b = backend({}, (_m, p) => (p === '/api/auth/logout' ? [200, { signed_in: false }] : undefined))
    window.location.hash = ''
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(await screen.findByText('Sign in to duet')).toBeInTheDocument()
    expect(posts(b.calls)).toContain('logout')
  })
})

describe('history and navigation', () => {
  it('lists sessions, reopens one, and shows legacy sessions as read-only', async () => {
    backend()
    window.location.hash = ''
    render(<App />)
    const nav = await screen.findByRole('navigation', { name: 'Session history' })
    expect(await within(nav).findByText('CLI · read-only')).toBeInTheDocument()
    await userEvent.click(within(nav).getByRole('link', { name: /How should we add offline/ }))
    expect(window.location.hash).toBe(`#/s/${ID}`)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    expect(FakeEventSource.last.url).toBe(`/api/sessions/${ID}/events`)
  })
  it('collapses and reopens the history', async () => {
    backend()
    render(<App />)
    await screen.findByRole('navigation', { name: 'Session history' })
    await userEvent.click(screen.getByRole('button', { name: 'Collapse history' }))
    expect(screen.getByRole('navigation', { name: 'Session history', hidden: true })).toHaveClass('-translate-x-full')
    await userEvent.click(screen.getByRole('button', { name: 'Open history' }))
    expect(screen.getByRole('navigation', { name: 'Session history' })).toHaveClass('translate-x-0')
  })
  it('toggles between dark and light and remembers it', async () => {
    backend()
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Switch to dark theme/ }))
    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem('duet.theme')).toBe('dark')
    await userEvent.click(screen.getByRole('button', { name: /Switch to light theme/ }))
    expect(document.documentElement).not.toHaveClass('dark')
  })
})

describe('the live conversation', () => {
  it('renders the messages and the real step progress from the stream', async () => {
    await open({ run_state: 'running', calls: 1, worker: { phase: 'running', step: 'critique', round: 1, waiting_on: ['codex'] } })
    expect(await screen.findByRole('article', { name: /claude, Proposal, round 1/ })).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'codex is working on the critique' })).toBeInTheDocument()
    expect(screen.getByRole('separator')).toHaveTextContent('Round 1 · Proposals')
  })
  it('does not invent progress when nothing is running', async () => {
    await open({ run_state: 'paused', worker: { phase: 'between_steps', waiting_on: [] } })
    await screen.findByRole('article', { name: /claude, Proposal/ })
    expect(screen.queryByRole('status', { name: /is working on/ })).toBeNull()
    expect(screen.getByText(/Paused after a finished step/)).toBeInTheDocument()
  })
  it('refetches the conversation when a new call completes', async () => {
    const { state, calls } = await open({ run_state: 'running', calls: 1 })
    await screen.findByRole('article', { name: /claude, Proposal/ })
    state.messages = [proposalMessage(), proposalMessage({ index: 1, agent: 'codex' })]
    push(detail({ run_state: 'running', calls: 2 }))
    expect(await screen.findByRole('article', { name: /codex, Proposal/ })).toBeInTheDocument()
    expect(calls.filter((c) => c.path.endsWith('/messages'))).toHaveLength(2)
  })
  it('warns when the connection drops, keeps the last state, and clears the warning on reconnect', async () => {
    await open({ run_state: 'running', calls: 1 })
    act(() => FakeEventSource.last.fail(false))
    expect(await screen.findByText(/Connection lost. Reconnecting/)).toBeInTheDocument()
    expect(screen.getByRole('article', { name: /claude, Proposal/ })).toBeInTheDocument()
    push(detail({ run_state: 'running', calls: 1 }))
    await waitFor(() => expect(screen.queryByText(/Connection lost/)).toBeNull())
  })
  it('survives the browser giving up and reconnects with a fresh stream', async () => {
    await open({ run_state: 'running', calls: 1 })
    const first = FakeEventSource.last
    act(() => first.fail(true))
    await waitFor(() => expect(FakeEventSource.instances.length).toBe(2), { timeout: 4000 })
    push(detail({ run_state: 'paused', calls: 2 }), 'snapshot')
    expect(await screen.findByText('Paused', { selector: 'span' })).toBeInTheDocument()
  })
  it('says when the session does not exist', async () => {
    installEventSource()
    installFetch((_m, p) => {
      if (p === '/api/auth/session') return [200, { csrf_token: 't', max_active_sessions: 1 }]
      if (p === '/api/sessions') return [200, { sessions: [] }]
      return [404, { detail: 'not found' }]
    })
    window.location.hash = `#/s/${ID}`
    render(<App />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    act(() => FakeEventSource.last.fail(true))
    expect(await screen.findByText(/does not exist/)).toBeInTheDocument()
  })
})

describe('lifecycle controls against the backend', () => {
  it.each([
    ['not_started', ['Start discussion', 'Finalize']],
    ['running', ['Pause after this step', 'Stop now', 'Finalize']],
    ['pausing', ['Pause after this step', 'Stop now', 'Finalize']],
    ['paused', ['Resume', 'Finalize']],
    ['error', ['Resume', 'Finalize']],
  ] as [RunState, string[]][])('shows the right buttons when %s', async (state, labels) => {
    await open({ run_state: state })
    const group = await screen.findByRole('group', { name: 'Session controls' })
    expect(within(group).getAllByRole('button').map((b) => b.textContent)).toEqual(labels)
  })
  it('starts the discussion once, even if clicked twice', async () => {
    const { calls } = await open({ run_state: 'not_started' })
    const start = await screen.findByRole('button', { name: /Start discussion/ })
    act(() => { start.click(); start.click() })
    await waitFor(() => expect(posts(calls)).toContain('start'))
    expect(posts(calls).filter((p) => p === 'start')).toHaveLength(1)
  })
  it('sends the CSRF token with every write', async () => {
    const { calls } = await open({ run_state: 'running' })
    await userEvent.click(await screen.findByRole('button', { name: /Pause after this step/ }))
    await waitFor(() => expect(posts(calls)).toContain('pause'))
    expect(calls.find((c) => c.path.endsWith('/pause'))!.headers['X-CSRF-Token']).toBe('csrf1')
  })
  it('pausing is immediate to request but described as waiting; stopping asks first', async () => {
    const { calls } = await open({ run_state: 'running' })
    await userEvent.click(await screen.findByRole('button', { name: 'Stop now' }))
    expect(posts(calls)).not.toContain('stop')
    await userEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Stop now' }))
    await waitFor(() => expect(posts(calls)).toContain('stop'))
    push(detail({ run_state: 'stopped' }))
    expect(await screen.findByText(/Stopped immediately/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Resume' })).toBeEnabled()
  })
  it('shows pausing as its own state', async () => {
    await open({ run_state: 'pausing' })
    expect((await screen.findAllByText('Pausing…')).length).toBeGreaterThan(0)
    expect(screen.getByText(/step in progress will finish first/)).toBeInTheDocument()
  })
  it('shows a backend refusal and refreshes instead of pretending it worked', async () => {
    const b = await open({ run_state: 'running' }, (_m, p) => (p.endsWith('/pause') ? [409, { detail: 'cannot do this while the session is paused', code: 'conflict' }] : undefined))
    await userEvent.click(await screen.findByRole('button', { name: /Pause after this step/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot do this while the session is paused')
    expect(b.state.acted).toEqual([])
  })
  it('an error session explains what failed and that resume retries only that', async () => {
    await open({ run_state: 'error', status: 'error', last_error: { provider: 'codex', kind: 'timeout', message: 'no answer after 301s' } })
    expect(await screen.findByText(/A call failed: codex \(timeout\)/)).toBeInTheDocument()
    expect(screen.getByText(/Resume retries only what failed/)).toBeInTheDocument()
  })
  it('legacy sessions are read-only with no controls', async () => {
    await open({ controllable: false, run_state: 'not_started' })
    expect(await screen.findByText('Read-only')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Session controls' })).toBeNull()
  })
})

describe('Codex consent', () => {
  it('asks before starting, never starts without it, and continues after it is given', async () => {
    const { state, calls } = await open({ run_state: 'not_started' })
    state.consent = true
    await userEvent.click(await screen.findByRole('button', { name: /Start discussion/ }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('WARNING: permission change')
    expect(posts(calls)).not.toContain('start')
    await userEvent.click(within(dialog).getByRole('checkbox'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow and continue' }))
    await waitFor(() => expect(posts(calls)).toEqual(['consent', 'start']))
    expect(calls.find((c) => c.path.endsWith('/consent') && c.method === 'POST')!.body).toEqual({ acknowledged: true })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
  it('declining leaves the session unstarted', async () => {
    const { state, calls } = await open({ run_state: 'not_started' })
    state.consent = true
    await userEvent.click(await screen.findByRole('button', { name: /Start discussion/ }))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Not now' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(posts(calls)).toEqual([])
  })
  it('a backend that demands consent anyway opens the dialog', async () => {
    await open({ run_state: 'not_started' }, (_m, p) =>
      p.endsWith('/start') ? [409, { detail: 'consent', code: 'consent_required', repo: null, warning: 'BACKEND WARNING' }] : undefined)
    await userEvent.click(await screen.findByRole('button', { name: /Start discussion/ }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('BACKEND WARNING')
  })
})

describe('deliverable', () => {
  const finalized = { run_state: 'finalized' as RunState, status: 'finalized' as const, stop_reason: 'completed', has_deliverable: true, unresolved: 2 }
  it('opens in its own readable view, with limitations and unresolved disagreements called out', async () => {
    await open(finalized)
    await userEvent.click(await screen.findByRole('tab', { name: 'Deliverable' }))
    expect(await screen.findByRole('heading', { name: 'Final deliverable' })).toBeInTheDocument()
    expect(await screen.findByText('unresolved', { selector: 'strong' })).toBeInTheDocument()
    expect(screen.getByText(/2 point\(s\) remain unresolved/)).toBeInTheDocument()
    expect(screen.getByText(/not confirmation from you/)).toBeInTheDocument()
  })
  it('copies the Markdown and links the download', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    await open(finalized)
    await userEvent.click(await screen.findByRole('tab', { name: 'Deliverable' }))
    await userEvent.click(await screen.findByRole('button', { name: /Copy Markdown/ }))
    expect(writeText).toHaveBeenCalledWith('# Plan\n\nKeep **unresolved** disagreements.')
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Download/ })).toHaveAttribute('href', `/api/sessions/${ID}/deliverable.md?download=true`)
  })
  it('reports a copy failure honestly', async () => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: vi.fn().mockRejectedValue(new Error('no')) }, configurable: true })
    document.execCommand = vi.fn().mockReturnValue(false)
    await open(finalized)
    await userEvent.click(await screen.findByRole('tab', { name: 'Deliverable' }))
    await userEvent.click(await screen.findByRole('button', { name: /Copy Markdown/ }))
    expect(await screen.findByRole('button', { name: 'Copy failed' })).toBeInTheDocument()
  })
  it('states the explicit completion reason on the conversation', async () => {
    await open({ ...finalized, stop_reason: 'budget: max_model_calls' })
    expect(await screen.findByText('Finalized — budget: max_model_calls')).toBeInTheDocument()
    expect(screen.getByText(/budget limit was reached/)).toBeInTheDocument()
  })
})

describe('details are secondary and expandable', () => {
  it('stay closed until asked for, then open the decision log', async () => {
    await open({ items: [] })
    await screen.findByRole('button', { name: 'Toggle details' })
    expect(screen.queryByLabelText('Session details')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Toggle details' }))
    const panel = await screen.findByLabelText('Session details')
    expect(within(panel).getByText('Decision log')).toBeInTheDocument()
    expect(within(panel).getByText('Usage')).toBeInTheDocument()
  })
})
