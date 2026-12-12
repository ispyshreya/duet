import { vi } from 'vitest'
import type { AgentInfo, AgentMessage, CallRecord, Item, Options, SessionDetail, SessionSummary } from '../lib/types'

// --- EventSource ------------------------------------------------------------------------------

export class FakeEventSource {
  static instances: FakeEventSource[] = []
  static CLOSED = 2
  url: string
  readyState = 0
  onerror: ((e: Event) => void) | null = null
  closed = false
  private listeners = new Map<string, ((e: Event) => void)[]>()
  constructor(url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }
  addEventListener(type: string, fn: (e: Event) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn])
  }
  close() { this.closed = true; this.readyState = 2 }
  emit(type: string, data: unknown = {}) {
    this.readyState = 1
    const event = new MessageEvent(type, { data: JSON.stringify(data) })
    this.listeners.get(type)?.forEach((fn) => fn(event))
  }
  /** The browser lost the connection. closed=false: it is retrying by itself. closed=true: it gave up. */
  fail(closed: boolean) {
    this.readyState = closed ? 2 : 0
    this.onerror?.(new Event('error'))
  }
  static reset() { FakeEventSource.instances = [] }
  static get last() { return FakeEventSource.instances[FakeEventSource.instances.length - 1] }
}

export function installEventSource() {
  FakeEventSource.reset()
  vi.stubGlobal('EventSource', FakeEventSource)
}

// --- fetch ------------------------------------------------------------------------------------

export type Reply = [number, unknown]
export type Handler = (method: string, path: string, body: any) => Reply | undefined
export interface Call { method: string; path: string; body: any; headers: Record<string, string> }

export function installFetch(handler: Handler) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    const body = init.body ? JSON.parse(init.body as string) : undefined
    calls.push({ method, path: input, body, headers: (init.headers ?? {}) as Record<string, string> })
    const [status, payload] = handler(method, input, body) ?? [404, { detail: 'not found' }]
    return new Response(typeof payload === 'string' ? payload : JSON.stringify(payload), { status })
  }))
  return calls
}

// --- data -------------------------------------------------------------------------------------

export const ID = '20261211-101010-abcdef'
export const ID2 = '20261211-111111-bcdef0'

export const agents = (over: Partial<AgentInfo>[] = []): AgentInfo[] => [
  { name: 'claude', provider: 'claude', model: 'sonnet', effort: null, role: 'peer', ...over[0] },
  { name: 'codex', provider: 'codex', model: 'gpt-x', effort: 'high', role: 'peer', ...over[1] },
]

export const summary = (over: Partial<SessionSummary> = {}): SessionSummary => ({
  id: ID, topic: 'How should we add offline support?', created: new Date().toISOString(), status: 'active', run_state: 'not_started',
  step: 'propose', round: 1, max_rounds: 2, mode: 'symmetric', stop_reason: null, agents: agents(), calls: 0, elapsed_s: 0,
  unresolved: 0, has_deliverable: false, controllable: true, ...over,
})

export const item = (over: Partial<Item> = {}): Item => ({
  id: 'claude-1', text: 'Use a queue', author: 'claude', kind: 'decision', agreement: 'agreed', reviewed: true, withdrawn: false,
  merged_into: null, citations: [], citation_check: 'none', verification: 'n/a', verified_by: null, support_failure: null,
  support_reason: null, objections: [], refinements: [], rebuttal: null, basis: 'judgment', impact: 3,
  status: 'eligible; claim type: judgment', open: false, ...over,
})

export const record = (over: Partial<CallRecord> = {}): CallRecord => ({
  provider: 'claude', agent: 'claude', effort: null, step: 'propose', round: 1, is_repair: false, error_kind: null,
  error_message: null, wall_s: 2, input_tokens: 1000, cached_input_tokens: 400, output_tokens: 50, cost_usd: 0.0123,
  cost_is_estimate: true, model: 'sonnet', tool_calls: 0, ...over,
})

export const detail = (over: Partial<SessionDetail> = {}): SessionDetail => ({
  ...summary(), repo: null, has_context: false, context_chars: 0, early_stop: false, tokens_saved_estimate: null,
  last_error: null, items: [], notes: [], call_records: [], unresolved_ids: [], limits: [], usage: [],
  budget: { max_model_calls: 12, max_elapsed_seconds: 900, max_cost_usd: null, max_total_tokens: null },
  worker: {}, ...over,
})

export const proposalMessage = (over: Partial<AgentMessage> = {}): AgentMessage => ({
  index: 0, kind: 'agent', round: 1, step: 'propose', agent: 'claude', repair: false, error: null, wall_s: 1.5, model: 'sonnet',
  content: {
    interpretation: 'Plan offline support', request_kind: 'general', summary: 'Start with reads.',
    items: [{ text: 'Cache **reads** first', citations: ['app.py:1-3'], basis: 'judgment', impact: 4, impact_reason: 'fast value', timing: 'next' }],
    questions: [{ question: 'Which screens matter?', changes_plan: 'scope' }],
  }, ...over,
})

export const options = (over: Partial<Options> = {}): Options => ({
  providers: {
    claude: { configured: true, executable_found: true, efforts: ['low', 'medium', 'high'], models_from_config: ['sonnet'], model_hint: 'claude hint' },
    codex: { configured: true, executable_found: true, efforts: ['low', 'high'], models_from_config: ['gpt-x'], model_hint: 'codex hint' },
  },
  modes: [{ id: 'symmetric', roles: ['peer', 'peer'] }, { id: 'propose-critique', roles: ['proposer', 'critic'] }],
  defaults: {
    mode: 'symmetric', max_rounds: 2, agents: agents(),
    budget: { max_model_calls: 12, max_elapsed_seconds: 900, max_cost_usd: null, max_total_tokens: null },
  },
  bounds: { max_rounds: 6, max_model_calls: 200, max_elapsed_seconds: 14400, max_cost_usd: 1000, max_total_tokens: 50000000 },
  limits: { max_topic_chars: 4000, max_context_chars: 30000, agent_name_pattern: '^[a-z][a-z0-9_]{0,23}$', model_pattern: '^[A-Za-z0-9][A-Za-z0-9._:/\\[\\]\\-]{0,99}$' },
  max_active_sessions: 1, codex_consent: 'WARNING: Codex changes permissions.', ...over,
})
