import type { AgentInfo, Mode, Options, ProviderName, Role } from './types'

export interface AgentForm { name: string; provider: ProviderName; model: string; effort: string; role: Role; nameTouched: boolean }
export interface Form {
  topic: string
  context: string
  repo: string
  mode: Mode
  rounds: string
  agents: [AgentForm, AgentForm]
  maxCalls: string
  maxMinutes: string
  maxCost: string
  maxTokens: string
}

export type Errors = Record<string, string>

const toAgent = (a: AgentInfo): AgentForm => ({ name: a.name, provider: a.provider, model: a.model, effort: a.effort ?? '', role: a.role, nameTouched: a.name !== a.provider })

export function initialForm(o: Options): Form {
  const [a, b] = o.defaults.agents
  return {
    topic: '', context: '', repo: '', mode: o.defaults.mode, rounds: String(o.defaults.max_rounds),
    agents: [toAgent(a), toAgent(b)],
    maxCalls: '', maxMinutes: '', maxCost: '', maxTokens: '',
  }
}

export const rolesFor = (mode: Mode): [Role, Role] => (mode === 'symmetric' ? ['peer', 'peer'] : ['proposer', 'critic'])

export function withMode(form: Form, mode: Mode): Form {
  const [r0, r1] = rolesFor(mode)
  return { ...form, mode, agents: [{ ...form.agents[0], role: r0 }, { ...form.agents[1], role: r1 }] }
}

export function withRole(form: Form, index: 0 | 1, role: Role): Form {
  if (form.mode === 'symmetric') return form
  const other: Role = role === 'proposer' ? 'critic' : 'proposer'
  const agents = [...form.agents] as [AgentForm, AgentForm]
  agents[index] = { ...agents[index], role }
  agents[index === 0 ? 1 : 0] = { ...agents[index === 0 ? 1 : 0], role: other }
  return { ...form, agents }
}

/** Switching provider keeps the name unique and drops an effort the new provider does not offer. */
export function withProvider(form: Form, index: 0 | 1, provider: ProviderName, o: Options): Form {
  const agents = [...form.agents] as [AgentForm, AgentForm]
  const current = agents[index]
  const otherName = agents[index === 0 ? 1 : 0].name
  let name = current.name
  if (!current.nameTouched) {
    name = provider
    if (name === otherName) name = `${provider}_${index + 1}`
  }
  const effort = o.providers[provider].efforts.includes(current.effort) ? current.effort : ''
  const model = o.providers[provider].models_from_config.includes(current.model) ? current.model : (o.providers[provider].models_from_config[0] ?? '')
  agents[index] = { ...current, provider, name, effort, model }
  return { ...form, agents }
}

function positive(text: string, label: string, max: number, whole: boolean, errors: Errors, key: string) {
  if (text.trim() === '') return
  const n = Number(text)
  if (!Number.isFinite(n) || n <= 0) errors[key] = `${label} must be a number above zero.`
  else if (whole && !Number.isInteger(n)) errors[key] = `${label} must be a whole number.`
  else if (n > max) errors[key] = `${label} cannot be more than ${max.toLocaleString()}.`
}

/** The same rules the backend applies, using the limits the backend reports. The backend still decides. */
export function validate(form: Form, o: Options): Errors {
  const e: Errors = {}
  if (!form.topic.trim()) e.topic = 'Say what you want the agents to plan.'
  else if (form.topic.trim().length > o.limits.max_topic_chars) e.topic = `Keep the question under ${o.limits.max_topic_chars.toLocaleString()} characters.`
  if (form.context.length > o.limits.max_context_chars) e.context = `Shared context is limited to ${o.limits.max_context_chars.toLocaleString()} characters (you have ${form.context.length.toLocaleString()}).`
  if (form.repo.length > 1000) e.repo = 'That path is too long.'
  const rounds = Number(form.rounds)
  if (!Number.isInteger(rounds) || rounds < 1 || rounds > o.bounds.max_rounds) e.rounds = `Rounds must be a whole number from 1 to ${o.bounds.max_rounds}.`
  const name = new RegExp(o.limits.agent_name_pattern)
  const model = new RegExp(o.limits.model_pattern)
  form.agents.forEach((a, i) => {
    if (!name.test(a.name)) e[`agent${i}.name`] = 'Use lower-case letters, digits and underscores, starting with a letter.'
    if (!a.model.trim()) e[`agent${i}.model`] = 'Choose a model.'
    else if (!model.test(a.model.trim())) e[`agent${i}.model`] = 'Model names use letters, digits and . _ : / [ ] -, and cannot start with a dash.'
    const p = o.providers[a.provider]
    if (!p.configured) e[`agent${i}.provider`] = `${a.provider} is not configured in config.toml.`
    if (a.effort && !p.efforts.includes(a.effort)) e[`agent${i}.effort`] = `${a.provider} does not support effort "${a.effort}".`
  })
  if (form.agents[0].name === form.agents[1].name && !e['agent1.name']) e['agent1.name'] = 'The two agents need different names.'
  positive(form.maxCalls, 'Model calls', o.bounds.max_model_calls, true, e, 'maxCalls')
  positive(form.maxMinutes, 'Time', o.bounds.max_elapsed_seconds / 60, false, e, 'maxMinutes')
  positive(form.maxCost, 'Cost', o.bounds.max_cost_usd, false, e, 'maxCost')
  positive(form.maxTokens, 'Tokens', o.bounds.max_total_tokens, true, e, 'maxTokens')
  return e
}

/** The request body for POST /api/sessions. Blank budget fields are left out so the configured defaults apply. */
export function toRequest(form: Form) {
  const budget: Record<string, number> = {}
  if (form.maxCalls.trim()) budget.max_model_calls = Number(form.maxCalls)
  if (form.maxMinutes.trim()) budget.max_elapsed_seconds = Math.round(Number(form.maxMinutes) * 60)
  if (form.maxCost.trim()) budget.max_cost_usd = Number(form.maxCost)
  if (form.maxTokens.trim()) budget.max_total_tokens = Number(form.maxTokens)
  return {
    topic: form.topic.trim(),
    context: form.context.trim() || null,
    repo: form.repo.trim() || null,
    mode: form.mode,
    max_rounds: Number(form.rounds),
    agents: form.agents.map((a) => ({
      name: a.name, provider: a.provider, model: a.model.trim(), effort: a.effort || null, role: a.role,
    })),
    ...(Object.keys(budget).length ? { budget } : {}),
  }
}
