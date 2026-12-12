import { describe, expect, it } from 'vitest'
import { actionStates, reasonGloss } from '../lib/actions'
import { initialForm, rolesFor, toRequest, validate, withMode, withProvider, withRole } from '../lib/form'
import { relativeTime, snippet } from '../lib/format'
import { parseRoute } from '../lib/route'
import type { Action, RunState } from '../lib/types'
import { aggregate, costText, perAgent } from '../lib/usage'
import { options, record } from './fakes'

const enabled = (s: RunState, c = true) =>
  Object.entries(actionStates(s, c)).filter(([, v]) => v.enabled).map(([k]) => k as Action).sort()

describe('which controls are offered', () => {
  it.each([
    ['not_started', ['finalize', 'start']],
    ['running', ['finalize', 'pause', 'stop']],
    ['pausing', ['finalize', 'stop']],
    ['finalizing', []],
    ['paused', ['finalize', 'resume']],
    ['stopped', ['finalize', 'resume']],
    ['interrupted', ['finalize', 'resume']],
    ['error', ['finalize', 'resume']],
    ['finalized', []],
  ] as [RunState, Action[]][])('%s', (state, expected) => {
    expect(enabled(state)).toEqual(expected)
  })

  it('offers nothing for a read-only (command-line) session, and says why', () => {
    for (const s of ['not_started', 'running', 'paused', 'finalized'] as RunState[]) expect(enabled(s, false)).toEqual([])
    expect(actionStates('paused', false).resume.why).toMatch(/read-only/)
  })

  it('pausing and stopping are different promises', () => {
    expect(actionStates('running', true).pause.enabled).toBe(true)
    expect(actionStates('pausing', true).pause.enabled).toBe(false)
    expect(actionStates('pausing', true).stop.enabled).toBe(true)
  })

  it('explains stop reasons without hiding them', () => {
    expect(reasonGloss('early stop: every critic reported no new objections')).toMatch(/not turned into agreement/)
    expect(reasonGloss('budget: max_model_calls')).toMatch(/budget/)
    expect(reasonGloss('something new')).toBe('')
  })
})

describe('usage', () => {
  const calls = [
    record({ agent: 'claude', input_tokens: 1000, cached_input_tokens: 400, output_tokens: 50, cost_usd: 0.01 }),
    record({ agent: 'claude', input_tokens: 500, cached_input_tokens: 0, output_tokens: 20, cost_usd: 0.02 }),
    record({ agent: 'codex', provider: 'codex', input_tokens: 700, cached_input_tokens: 100, output_tokens: null, cost_usd: null, cost_is_estimate: false }),
  ]
  it('sums per agent with uncached input separate from cached', () => {
    const [claude, codex] = perAgent(calls)
    expect(claude).toMatchObject({ who: 'claude', calls: 2, input: 1100, cached: 400, output: 70 })
    expect(codex).toMatchObject({ who: 'codex', input: 600, output: null, cost: null })
  })
  it('labels estimates and partial totals, and never turns unknown into zero', () => {
    const [claude, codex] = perAgent(calls)
    expect(costText(claude)).toBe('$0.0300 (estimate)')
    expect(costText(codex)).toBe('n/a')
    const all = aggregate(calls)
    expect(costText(all)).toContain('estimate')
    expect(costText(all)).toContain('partial')
    expect(all.partialTokens).toBe(true)
  })
})

describe('the new-session form', () => {
  const o = options()
  const ok = () => ({ ...initialForm(o), topic: 'Plan it' })

  it('starts from the configured defaults', () => {
    const f = initialForm(o)
    expect(f.agents.map((a) => [a.name, a.provider, a.model, a.effort, a.role])).toEqual([
      ['claude', 'claude', 'sonnet', '', 'peer'], ['codex', 'codex', 'gpt-x', 'high', 'peer']])
    expect(validate(ok(), o)).toEqual({})
  })
  it('requires a topic and bounds every field using the backend limits', () => {
    const f = { ...ok(), topic: '  ', context: 'x'.repeat(30001), rounds: '9', maxCalls: '0', maxMinutes: '999999', maxCost: 'abc', maxTokens: '1.5' }
    expect(Object.keys(validate(f, o)).sort()).toEqual(['context', 'maxCalls', 'maxCost', 'maxMinutes', 'maxTokens', 'rounds', 'topic'])
  })
  it('checks names, models and efforts the way the backend does', () => {
    const f = ok()
    f.agents[0].name = 'Bad Name'
    f.agents[1].model = '--dangerously-skip'
    f.agents[1].effort = 'ultra'
    expect(validate(f, o)).toMatchObject({
      'agent0.name': expect.any(String), 'agent1.model': expect.stringContaining('cannot start with a dash'), 'agent1.effort': expect.any(String),
    })
  })
  it('rejects two agents with the same name and unconfigured providers', () => {
    const f = ok()
    f.agents[1].name = f.agents[0].name
    expect(validate(f, o)['agent1.name']).toMatch(/different names/)
    const unconfigured = options({ providers: { ...o.providers, codex: { ...o.providers.codex, configured: false } } })
    expect(validate(ok(), unconfigured)['agent1.provider']).toMatch(/not configured/)
  })
  it('same-provider pairing gets distinct names and keeps independent settings', () => {
    let f = ok()
    f = withProvider(f, 1, 'claude', o)
    expect(f.agents.map((a) => a.name)).toEqual(['claude', 'claude_2'])
    expect(f.agents[1].effort).toBe('high') // supported by claude too, so kept
    f.agents[1].model = 'haiku'
    expect(validate(f, o)).toEqual({})
    expect(toRequest(f).agents.map((a) => [a.provider, a.model])).toEqual([['claude', 'sonnet'], ['claude', 'haiku']])
  })
  it('drops an effort the new provider does not offer', () => {
    const f = ok()
    f.agents[0].effort = 'medium' // codex only offers low and high
    expect(withProvider(f, 0, 'codex', o).agents[0].effort).toBe('')
  })
  it('roles follow the mode and stay complementary', () => {
    expect(rolesFor('propose-critique')).toEqual(['proposer', 'critic'])
    let f = withMode(ok(), 'propose-critique')
    expect(f.agents.map((a) => a.role)).toEqual(['proposer', 'critic'])
    f = withRole(f, 1, 'proposer')
    expect(f.agents.map((a) => a.role)).toEqual(['critic', 'proposer'])
    expect(withMode(f, 'symmetric').agents.map((a) => a.role)).toEqual(['peer', 'peer'])
    expect(withRole(withMode(f, 'symmetric'), 0, 'critic').agents.map((a) => a.role)).toEqual(['peer', 'peer'])
  })
  it('builds the request, leaving blank budget fields out', () => {
    const f = { ...ok(), repo: ' C:/p ', context: ' bg ', maxMinutes: '5', maxCost: '0.5' }
    expect(toRequest(f)).toEqual({
      topic: 'Plan it', context: 'bg', repo: 'C:/p', mode: 'symmetric', max_rounds: 2,
      agents: [
        { name: 'claude', provider: 'claude', model: 'sonnet', effort: null, role: 'peer' },
        { name: 'codex', provider: 'codex', model: 'gpt-x', effort: 'high', role: 'peer' },
      ],
      budget: { max_elapsed_seconds: 300, max_cost_usd: 0.5 },
    })
    expect(toRequest(ok())).not.toHaveProperty('budget')
  })
})

describe('small helpers', () => {
  it('parses routes and ignores junk', () => {
    expect(parseRoute('#/new')).toEqual({ name: 'new' })
    expect(parseRoute('#/s/20261211-101010-abcdef')).toEqual({ name: 'session', id: '20261211-101010-abcdef' })
    expect(parseRoute('#/s/../../etc')).toEqual({ name: 'home' })
    expect(parseRoute('')).toEqual({ name: 'home' })
  })
  it('turns markdown into a one-line preview', () => {
    expect(snippet('Use **this**:\n```python\nx = 1\n```', 80)).toBe('Use this: x = 1')
    expect(snippet('a'.repeat(50), 10)).toHaveLength(10)
  })
  it('says how long ago', () => {
    const now = new Date('2026-12-11T12:00:00Z')
    expect(relativeTime('2026-12-11T11:59:50Z', now)).toBe('just now')
    expect(relativeTime('2026-12-11T11:00:00Z', now)).toBe('1 h ago')
  })
})
