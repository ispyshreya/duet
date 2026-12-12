import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Avatar, initials } from '../components/Agents'
import { ConsentDialog } from '../components/ConsentDialog'
import { ControlBar } from '../components/ControlBar'
import { DetailsPanel } from '../components/DetailsPanel'
import { Markdown } from '../components/Markdown'
import { MessageCard, Thinking } from '../components/Messages'
import { NewSession } from '../components/NewSession'
import { Sidebar } from '../components/Sidebar'
import type { Action, Item, RunState } from '../lib/types'
import { ApiError, resetAuth } from '../lib/api'
import { agents, detail, installFetch, item, options, proposalMessage, record, summary } from './fakes'

afterEach(() => { vi.unstubAllGlobals(); resetAuth() })

describe('Markdown from the agents', () => {
  it('shows raw HTML as text and drops unsafe links', () => {
    const { container } = render(<Markdown>{'<script>alert(1)</script> <img src=x onerror=alert(1)>\n\n[bad](javascript:alert(1)) [good](https://example.com)'}</Markdown>)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    expect(container.textContent).toContain('<script>alert(1)</script>')
    const links = [...container.querySelectorAll('a')]
    expect(links.every((a) => !(a.getAttribute('href') ?? '').toLowerCase().startsWith('javascript'))).toBe(true)
    const good = links.find((a) => a.textContent === 'good')!
    expect(good.getAttribute('rel')).toContain('noopener')
    expect(good.getAttribute('target')).toBe('_blank')
  })
  it('renders code blocks and tables readably', () => {
    const { container } = render(<Markdown>{'```python\nprint(1)\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |'}</Markdown>)
    expect(container.querySelector('pre code')?.textContent).toContain('print(1)')
    expect(container.querySelector('table')).not.toBeNull()
  })
})

describe('agent identity', () => {
  it('two agents of one provider still look different', () => {
    expect(initials('claude')).not.toBe(initials('codex'))
    expect(initials('claude')).toBe('Cl')
    expect(initials('claude_2')).toBe('C2')
    const same = agents([{}, { name: 'claude_2', provider: 'claude', model: 'haiku' }])
    const { container } = render(<><Avatar name="claude" slot={0} /><Avatar name="claude_2" slot={1} /></>)
    const [a, b] = [...container.querySelectorAll('span')]
    expect(a.className).not.toBe(b.className)
    expect(same.map((x) => x.provider)).toEqual(['claude', 'claude'])
  })
})

describe('messages', () => {
  const ag = agents()
  const items = new Map<string, Item>([['codex-1', item({ id: 'codex-1', text: 'Write **tests** first', author: 'codex' })]])
  it('renders a proposal with its decisions, chips, citations and questions', () => {
    render(<MessageCard message={proposalMessage()} agents={ag} items={items} />)
    const card = screen.getByRole('article', { name: /claude, Proposal, round 1/ })
    expect(within(card).getByText('Start with reads.')).toBeInTheDocument()
    expect(within(card).getByText('reads')).toBeInTheDocument()
    expect(within(card).getByText('impact 4/5')).toBeInTheDocument()
    expect(within(card).getByText('app.py:1-3')).toBeInTheDocument()
    expect(within(card).getByText(/Which screens matter/)).toBeInTheDocument()
  })
  it('renders critiques with the referenced decision text, and keeps the raw answer behind a toggle', async () => {
    const message = { ...proposalMessage({ step: 'critique', agent: 'claude' }), content: {
      accept: [{ item_id: 'codex-1', addition: 'and log it' }], object: [{ item_id: 'codex-1', reason: 'too slow', needs_user: true }],
      replace: [{ item_id: 'codex-1', text: 'Use a cron job', reason: 'simpler' }], new: [], user_questions: [{ question: 'Budget?' }],
      note: 'Mostly aligned.', no_new_objections: false } }
    render(<MessageCard message={message} agents={ag} items={items} />)
    expect(screen.getAllByText(/Write tests first/).length).toBeGreaterThan(0)
    expect(screen.getByText('Adds: and log it')).toBeInTheDocument()
    expect(screen.getByText('too slow')).toBeInTheDocument()
    expect(screen.getByText(/Only you can settle/)).toBeInTheDocument()
    expect(screen.getByText('Mostly aligned.')).toBeInTheDocument()
    expect(screen.queryByText(/"accept"/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /raw structured answer/ }))
    expect(screen.getByText(/"accept"/)).toBeInTheDocument()
  })
  it('shows a failed call plainly and a retry marker', () => {
    render(<MessageCard message={proposalMessage({ content: null, error: { kind: 'malformed', message: 'unknown decision id' }, repair: true })} agents={ag} items={items} />)
    expect(screen.getByText(/This call failed/)).toBeInTheDocument()
    expect(screen.getByText('retry')).toBeInTheDocument()
  })
  it('shows actual progress, not streamed text', () => {
    render(<Thinking name="codex" step="critique" agents={ag} />)
    expect(screen.getByRole('status', { name: 'codex is working on the critique' })).toBeInTheDocument()
  })
})

describe('session controls', () => {
  const setup = (state: RunState, over: { pending?: Action | null; controllable?: boolean } = {}) => {
    const onAction = vi.fn()
    render(<ControlBar runState={state} controllable={over.controllable ?? true} pending={over.pending ?? null} onAction={onAction} />)
    return onAction
  }
  const names = () => screen.queryAllByRole('button').map((b) => b.textContent)

  it('offers only what applies', () => {
    setup('not_started')
    expect(names()).toEqual(['Start discussion', 'Finalize'])
  })
  it('shows pause, stop and finalize while running', () => {
    setup('running')
    expect(names()).toEqual(['Pause after this step', 'Stop now', 'Finalize'])
  })
  it('after a pause or stop the choices are resume and finalize', () => {
    setup('paused')
    expect(names()).toEqual(['Resume', 'Finalize'])
  })
  it('disables pausing once it is already pausing, but still allows stopping', () => {
    setup('pausing')
    expect(screen.getByRole('button', { name: 'Pause after this step' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Stop now' })).toBeEnabled()
  })
  it('read-only sessions show no controls', () => {
    setup('not_started', { controllable: false })
    expect(screen.queryAllByRole('button')).toHaveLength(0)
    expect(screen.getByText('Read-only')).toBeInTheDocument()
  })
  it('a finalized session has none', () => {
    setup('finalized')
    expect(screen.queryAllByRole('button')).toHaveLength(0)
  })
  it('disables every control while a request is in flight, so nothing is sent twice', async () => {
    const onAction = setup('running', { pending: 'pause' })
    for (const b of screen.getAllByRole('button')) expect(b).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Pause after this step' }))
    expect(onAction).not.toHaveBeenCalled()
  })
  it('pause acts at once; stop and finalize ask first, and say what they do', async () => {
    const onAction = setup('running')
    await userEvent.click(screen.getByRole('button', { name: 'Pause after this step' }))
    expect(onAction).toHaveBeenCalledWith('pause')
    onAction.mockClear()
    await userEvent.click(screen.getByRole('button', { name: 'Stop now' }))
    expect(onAction).not.toHaveBeenCalled()
    const dialog = screen.getByRole('alertdialog')
    expect(dialog).toHaveTextContent(/different from pausing/)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(onAction).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Stop now' }))
    await userEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Stop now' }))
    expect(onAction).toHaveBeenCalledExactlyOnceWith('stop')
    onAction.mockClear()
    await userEvent.click(screen.getByRole('button', { name: 'Finalize' }))
    expect(screen.getByRole('alertdialog')).toHaveTextContent(/cannot be undone/)
    await userEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Finalize' }))
    expect(onAction).toHaveBeenCalledExactlyOnceWith('finalize')
  })
})

describe('consent dialog', () => {
  it('cannot be allowed until the warning is acknowledged', async () => {
    const onAllow = vi.fn()
    render(<ConsentDialog warning="WARNING: permissions change" repo={null} busy={false} error={null} onCancel={() => undefined} onAllow={onAllow} />)
    expect(screen.getByText(/WARNING: permissions change/)).toBeInTheDocument()
    const allow = screen.getByRole('button', { name: 'Allow and continue' })
    expect(allow).toBeDisabled()
    await userEvent.click(allow)
    expect(onAllow).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('checkbox'))
    await userEvent.click(allow)
    expect(onAllow).toHaveBeenCalledOnce()
  })
})

describe('sidebar', () => {
  const mk = (over = {}) => summary({ id: '20261211-101010-abcdef', ...over })
  it('lists sessions with title, status and age; marks command-line sessions read-only', () => {
    const list = [mk({ run_state: 'running' }), mk({ id: '20261211-111111-bcdef0', topic: 'Shopping cart', run_state: 'finalized', controllable: false, unresolved: 2 })]
    render(<Sidebar sessions={list} failed={false} route={{ name: 'home' }} collapsed={false} onToggle={() => undefined} />)
    expect(screen.getByText('How should we add offline support?')).toBeInTheDocument()
    expect(screen.getByText('Running')).toBeInTheDocument()
    expect(screen.getByText('CLI · read-only')).toBeInTheDocument()
    expect(screen.getByText('2 open')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /New session/ })).toHaveAttribute('href', '#/new')
  })
  it('marks the open session and handles empty and failed lists', () => {
    const { rerender } = render(<Sidebar sessions={[mk()]} failed={false} route={{ name: 'session', id: mk().id }} collapsed={false} onToggle={() => undefined} />)
    expect(screen.getByRole('link', { name: /How should we add offline/ })).toHaveAttribute('aria-current', 'page')
    rerender(<Sidebar sessions={[]} failed={false} route={{ name: 'home' }} collapsed={false} onToggle={() => undefined} />)
    expect(screen.getByText(/No sessions yet/)).toBeInTheDocument()
    rerender(<Sidebar sessions={null} failed route={{ name: 'home' }} collapsed={false} onToggle={() => undefined} />)
    expect(screen.getByRole('alert')).toHaveTextContent(/Could not load/)
  })
})

describe('details panel', () => {
  it('shows unresolved disagreements, evidence, per-agent and aggregate usage, with estimate wording', () => {
    const d = detail({
      status: 'finalized', run_state: 'finalized', stop_reason: 'early stop: every critic reported no new objections', early_stop: true, tokens_saved_estimate: 1234,
      items: [item({ id: 'claude-1', agreement: 'disputed', open: true, citations: ['app.py:1-3'], objections: [{ by: 'codex', reason: 'too complex', alternative: 'cron' }], status: 'open: disputed; claim type: judgment' })],
      call_records: [record(), record({ agent: 'codex', provider: 'codex', cost_usd: null, cost_is_estimate: false })],
    })
    render(<DetailsPanel detail={d} />)
    expect(screen.getByText(/Completion reason:/)).toBeInTheDocument()
    expect(screen.getByText(/not a measurement/)).toBeInTheDocument()
    expect(screen.getByText(/1,234 tokens/)).toBeInTheDocument()
    expect(screen.getAllByText('$0.0123 (estimate)').length).toBeGreaterThan(0)
    expect(screen.getAllByText('n/a').length).toBeGreaterThan(0)
    expect(screen.getByText('All agents')).toBeInTheDocument()
    expect(screen.getByText(/list-price estimates/)).toBeInTheDocument()
    expect(screen.getAllByText('too complex', { exact: false }).length).toBeGreaterThan(0)
    expect(screen.getAllByText('app.py:1-3').length).toBeGreaterThan(0)
  })
})

describe('new session form', () => {
  const renderForm = (o = options()) => {
    const calls = installFetch((m, p, body) => {
      if (p === '/api/auth/session') return [200, { csrf_token: 't', max_active_sessions: 1 }]
      if (p.startsWith('/api/providers/')) return [200, { configured: true, ok: true, kind: null, message: 'signed in' }]
      if (p === '/api/sessions' && m === 'POST') return [201, { ...summary(), consent_required: false, id: '20261211-101010-abcdef', body }]
      return undefined
    })
    const onCreated = vi.fn()
    render(<NewSession options={o} onCreated={onCreated} />)
    return { calls, onCreated }
  }
  const post = (calls: ReturnType<typeof installFetch>) => calls.filter((c) => c.method === 'POST' && c.path === '/api/sessions')

  it('blocks an empty question and sends nothing', async () => {
    const { calls } = renderForm()
    await userEvent.click(screen.getByRole('button', { name: 'Create session' }))
    expect(screen.getByText('Say what you want the agents to plan.')).toBeInTheDocument()
    expect(post(calls)).toHaveLength(0)
  })
  it('offers providers, efforts and models from the backend options only', () => {
    renderForm(options({ providers: { ...options().providers, claude: { ...options().providers.claude, efforts: ['low', 'max'] }, codex: { ...options().providers.codex, configured: false } } }))
    const effort = screen.getByLabelText('Reasoning effort', { selector: '#agent0-effort' })
    expect([...effort.querySelectorAll('option')].map((o) => o.textContent)).toEqual(['CLI default', 'low', 'max'])
    expect(screen.getAllByRole('option', { name: 'codex (not configured)' })[0]).toBeDisabled()
  })
  it('configures two agents of the same provider independently and submits the exact request', async () => {
    const { calls, onCreated } = renderForm()
    await userEvent.type(screen.getByLabelText('What should they plan?'), 'Pick a cache')
    await userEvent.selectOptions(document.querySelector('#agent1-provider')!, 'claude')
    expect(document.querySelector<HTMLInputElement>('#agent1-name')!.value).toBe('claude_2')
    await userEvent.selectOptions(document.querySelector('#agent0-effort')!, 'high')
    await userEvent.clear(document.querySelector('#agent1-model')!)
    await userEvent.type(document.querySelector('#agent1-model')!, 'haiku')
    await userEvent.click(screen.getByRole('button', { name: 'Create session' }))
    const [sent] = post(calls)
    expect(sent.body.agents).toEqual([
      { name: 'claude', provider: 'claude', model: 'sonnet', effort: 'high', role: 'peer' },
      { name: 'claude_2', provider: 'claude', model: 'haiku', effort: 'high', role: 'peer' },
    ])
    expect(onCreated).toHaveBeenCalled()
    expect(window.location.hash).toBe('#/s/20261211-101010-abcdef')
  })
  it('switching to proposer + critic sets complementary roles', async () => {
    const { calls } = renderForm()
    await userEvent.click(screen.getByRole('radio', { name: /Proposer \+ critic/ }))
    expect(document.querySelector<HTMLSelectElement>('#agent0-role')!.value).toBe('proposer')
    await userEvent.selectOptions(document.querySelector('#agent1-role')!, 'proposer')
    expect(document.querySelector<HTMLSelectElement>('#agent0-role')!.value).toBe('critic')
    await userEvent.type(screen.getByLabelText('What should they plan?'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Create session' }))
    expect(post(calls)[0].body).toMatchObject({ mode: 'propose-critique' })
    expect(post(calls)[0].body.agents.map((a: { role: string }) => a.role)).toEqual(['critic', 'proposer'])
  })
  it('discloses repository access and the Codex permission change', async () => {
    renderForm()
    expect(screen.getByText(/No repository\./)).toBeInTheDocument()
    expect(screen.getByText(/Codex on Windows changes file permissions/)).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Repository folder (optional)'), 'C:\\work')
    expect(screen.getByText(/both agents can read files in this folder/)).toBeInTheDocument()
    expect(screen.getByText(/Codex can also read outside it/)).toBeInTheDocument()
    expect(screen.queryByText(/No repository\./)).toBeNull()
    expect(screen.getByText(/never accepts this for you/)).toBeInTheDocument()
  })
  it('does not claim features that are not built', () => {
    renderForm()
    expect(screen.getByText(/Sequential relay.*planned but not available yet/)).toBeInTheDocument()
    expect(screen.queryByText(/intervene/i)).toBeNull()
  })
  it('validates budgets against the backend bounds', async () => {
    const { calls } = renderForm()
    await userEvent.type(screen.getByLabelText('What should they plan?'), 'x')
    await userEvent.click(screen.getByText(/Rounds and budget/))
    await userEvent.type(screen.getByLabelText('Model calls'), '9999')
    await userEvent.click(screen.getByRole('button', { name: 'Create session' }))
    expect(screen.getByText('Model calls cannot be more than 200.')).toBeInTheDocument()
    expect(post(calls)).toHaveLength(0)
  })
  it('shows the backend refusal and keeps the form', async () => {
    installFetch((m, p) => {
      if (p === '/api/auth/session') return [200, { csrf_token: 't', max_active_sessions: 1 }]
      if (p.startsWith('/api/providers/')) return [200, { configured: true, ok: false, kind: 'auth', message: 'not logged in' }]
      if (m === 'POST') return [422, { detail: 'repository is not a directory: C:\\nowhere' }]
      return undefined
    })
    render(<NewSession options={options()} onCreated={() => undefined} />)
    await userEvent.type(screen.getByLabelText('What should they plan?'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Create session' }))
    expect(await screen.findByText(/repository is not a directory/)).toBeInTheDocument()
    expect(screen.getByLabelText('What should they plan?')).toHaveValue('x')
    expect(screen.getAllByText(/not logged in/).length).toBeGreaterThan(0) // sign-in status is shown, not blocking
  })
  it('does not submit twice while the request is in flight', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((r) => { release = r })
    const fetchMock = vi.fn(async (path: string, init: RequestInit = {}) => {
      if (path === '/api/auth/session') return new Response(JSON.stringify({ csrf_token: 't', max_active_sessions: 1 }))
      if (path.startsWith('/api/providers/')) return new Response(JSON.stringify({ configured: true, ok: true, kind: null, message: '' }))
      if (init.method === 'POST') { await gate; return new Response(JSON.stringify({ ...summary(), consent_required: false }), { status: 201 }) }
      return new Response('{}', { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<NewSession options={options()} onCreated={() => undefined} />)
    await userEvent.type(screen.getByLabelText('What should they plan?'), 'x')
    const button = screen.getByRole('button', { name: 'Create session' })
    await userEvent.click(button)
    await userEvent.click(button)
    release()
    await vi.waitFor(() => expect(window.location.hash).toContain('#/s/'))
    expect(fetchMock.mock.calls.filter(([, i]) => (i as RequestInit | undefined)?.method === 'POST')).toHaveLength(1)
  })
})

void ApiError
