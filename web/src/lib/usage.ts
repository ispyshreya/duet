import type { CallRecord } from './types'

export interface Usage {
  who: string
  calls: number
  repairs: number
  wallS: number
  input: number | null // uncached
  cached: number | null
  output: number | null
  partialTokens: boolean
  cost: number | null
  costIsEstimate: boolean
  partialCost: boolean
  tools: number | null
}

function total(values: (number | null)[]): { sum: number | null; partial: boolean } {
  const known = values.filter((v): v is number => v !== null)
  return { sum: known.length ? known.reduce((a, b) => a + b, 0) : null, partial: known.length > 0 && known.length < values.length }
}

export function summarize(who: string, calls: CallRecord[]): Usage {
  const input = total(calls.map((c) => (c.input_tokens === null ? null : c.input_tokens - (c.cached_input_tokens ?? 0))))
  const cached = total(calls.map((c) => c.cached_input_tokens))
  const output = total(calls.map((c) => c.output_tokens))
  const cost = total(calls.map((c) => c.cost_usd))
  const tools = total(calls.map((c) => c.tool_calls))
  return {
    who,
    calls: calls.length,
    repairs: calls.filter((c) => c.is_repair).length,
    wallS: calls.reduce((a, c) => a + c.wall_s, 0),
    input: input.sum,
    cached: cached.sum,
    output: output.sum,
    partialTokens: input.partial || cached.partial || output.partial,
    cost: cost.sum,
    costIsEstimate: calls.some((c) => c.cost_is_estimate),
    partialCost: cost.partial,
    tools: tools.sum,
  }
}

export function perAgent(records: CallRecord[]): Usage[] {
  const names = [...new Set(records.map((r) => r.agent ?? r.provider))]
  return names.map((n) => summarize(n, records.filter((r) => (r.agent ?? r.provider) === n)))
}

export const aggregate = (records: CallRecord[]): Usage => summarize('All agents', records)

export function costText(u: Usage): string {
  if (u.cost === null) return 'n/a'
  const text = `$${u.cost.toFixed(4)}`
  const qualifiers = [u.costIsEstimate ? 'estimate' : '', u.partialCost ? 'partial: some calls report no cost' : ''].filter(Boolean)
  return qualifiers.length ? `${text} (${qualifiers.join(', ')})` : text
}
