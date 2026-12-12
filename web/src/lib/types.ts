export type RunState =
  | 'not_started' | 'running' | 'pausing' | 'finalizing'
  | 'paused' | 'stopped' | 'interrupted' | 'error' | 'finalized'

export type Role = 'peer' | 'proposer' | 'critic'
export type Mode = 'symmetric' | 'propose-critique'
export type ProviderName = 'claude' | 'codex'

export interface AgentInfo {
  name: string
  provider: ProviderName
  model: string
  effort: string | null
  role: Role
}

export interface SessionSummary {
  id: string
  topic: string
  created: string
  status: 'active' | 'finalized' | 'error'
  run_state: RunState
  step: string
  round: number
  max_rounds: number | null
  mode: Mode
  stop_reason: string | null
  agents: AgentInfo[]
  calls: number
  elapsed_s: number
  unresolved: number
  has_deliverable: boolean
  controllable: boolean
}

export interface Objection { by: string; reason: string; alternative: string | null }
export interface Refinement { by: string; text: string }

export interface Item {
  id: string
  text: string
  author: string
  kind: 'decision' | 'question'
  agreement: 'agreed' | 'disputed' | 'needs_user'
  reviewed: boolean
  withdrawn: boolean
  merged_into: string | null
  citations: string[]
  citation_check: 'valid' | 'invalid' | 'none'
  verification: 'verified' | 'unverified' | 'n/a'
  verified_by: string | null
  support_failure: string | null
  support_reason: string | null
  objections: Objection[]
  refinements: Refinement[]
  rebuttal: string | null
  basis: 'fact' | 'judgment' | 'assumption'
  impact: number | null
  status: string
  open: boolean
}

export interface CallRecord {
  provider: string
  agent: string | null
  effort: string | null
  step: string
  round: number
  is_repair: boolean
  error_kind: string | null
  error_message: string | null
  wall_s: number
  input_tokens: number | null
  cached_input_tokens: number | null
  output_tokens: number | null
  cost_usd: number | null
  cost_is_estimate: boolean
  model: string | null
  tool_calls: number | null
}

export interface WorkerInfo {
  phase?: string
  step?: string
  round?: number
  waiting_on?: string[]
  exit_reason?: string | null
  error?: string | null
  updated?: number
}

export interface SessionDetail extends SessionSummary {
  repo: string | null
  has_context: boolean
  context_chars: number
  early_stop: boolean
  tokens_saved_estimate: number | null
  last_error: { provider: string; kind: string; message: string } | null
  items: Item[]
  notes: { agent: string; step: string; round: number; text: string }[]
  call_records: CallRecord[]
  unresolved_ids: string[]
  limits: string[] | null
  budget: { max_model_calls: number; max_elapsed_seconds: number; max_cost_usd: number | null; max_total_tokens: number | null } | null
  usage: string[] | null
  worker: WorkerInfo
}

export interface AgentMessage {
  index: number
  kind: 'agent'
  round: number
  step: string
  agent: string
  repair: boolean
  error: { kind: string; message: string } | null
  content: Record<string, unknown> | null
  wall_s: number | null
  model: string | null
}
export interface SystemMessage { index: number; kind: 'system'; text: string }
export type Message = AgentMessage | SystemMessage

export interface ProviderOption {
  configured: boolean
  executable_found: boolean
  efforts: string[]
  models_from_config: string[]
  model_hint: string
}

export interface Options {
  providers: Record<ProviderName, ProviderOption>
  modes: { id: Mode; roles: Role[] }[]
  defaults: {
    mode: Mode
    max_rounds: number
    agents: AgentInfo[]
    budget: { max_model_calls: number; max_elapsed_seconds: number; max_cost_usd: number | null; max_total_tokens: number | null }
  }
  bounds: { max_rounds: number; max_model_calls: number; max_elapsed_seconds: number; max_cost_usd: number; max_total_tokens: number }
  limits: { max_topic_chars: number; max_context_chars: number; agent_name_pattern: string; model_pattern: string }
  max_active_sessions: number
  codex_consent: string
}

export interface ProviderStatus { configured: boolean; ok: boolean; kind: string | null; message: string }
export interface ConsentStatus { required: boolean; repo: string | null; warning: string | null }

export type Action = 'start' | 'pause' | 'resume' | 'stop' | 'finalize'
