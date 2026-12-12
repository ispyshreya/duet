import type { ReactNode } from 'react'
import { reasonGloss } from '../lib/actions'
import { num, seconds, snippet } from '../lib/format'
import type { AgentInfo, Item, SessionDetail } from '../lib/types'
import { aggregate, costText, perAgent, type Usage } from '../lib/usage'
import { Avatar, agentBadge, slotOf } from './Agents'
import { Markdown } from './Markdown'
import { Chip, Pill, cx } from './ui'

function Panel({ title, badge, defaultOpen = false, children }: { title: string; badge?: ReactNode; defaultOpen?: boolean; children: ReactNode }) {
  return (
    <details open={defaultOpen} className="group rounded-xl border border-line bg-surface">
      <summary className="flex items-center justify-between gap-2 px-4 py-3 text-sm font-medium">
        <span>{title}</span>
        <span className="flex items-center gap-2">{badge}<span className="text-faint transition group-open:rotate-90" aria-hidden>›</span></span>
      </summary>
      <div className="border-t border-line px-4 py-3 text-sm">{children}</div>
    </details>
  )
}

function ItemCard({ item }: { item: Item }) {
  return (
    <details className="rounded-lg border border-line bg-bg/50">
      <summary className="flex items-start gap-2 px-3 py-2">
        <code className="mt-0.5 shrink-0 rounded border border-line bg-panel px-1.5 text-[11px]">{item.id}</code>
        <span className="min-w-0 flex-1">{snippet(item.text, 140)}</span>
        <Pill tone={item.agreement === 'agreed' ? 'live' : item.agreement === 'disputed' ? 'bad' : 'warn'}>{item.agreement.replace('_', ' ')}</Pill>
      </summary>
      <div className="space-y-2 border-t border-line px-3 py-2 text-[13px]">
        <Markdown>{item.text}</Markdown>
        <p className="text-muted">{item.status}</p>
        <div className="flex flex-wrap gap-1.5">
          <Chip title="Whether a second agent checked the cited lines">verification: {item.verification}</Chip>
          <Chip>citations: {item.citation_check}</Chip>
          <Chip>{item.basis}</Chip>
          {item.verified_by === 'user' && <Chip>confirmed by you</Chip>}
        </div>
        {item.citations.length > 0 && (
          <p>Evidence: {item.citations.map((c) => <code key={c} className="mr-1.5 font-mono text-xs">{c}</code>)}</p>
        )}
        {item.support_failure && <p className="text-bad">Quote check failed ({item.support_failure}){item.support_reason ? `: ${item.support_reason}` : ''}</p>}
        {item.refinements.map((r, i) => <p key={i}><b>{r.by}</b> adds: {r.text}</p>)}
        {item.objections.map((o, i) => (
          <p key={i} className="border-l-2 border-bad/60 pl-2"><b>{o.by}</b> objects: {o.reason}{o.alternative ? <> Alternative: <i>{o.alternative}</i></> : null}</p>
        ))}
        {item.rebuttal && <p><b>{item.author}</b> replies: {item.rebuttal}</p>}
      </div>
    </details>
  )
}

function UsageRow({ u, agents }: { u: Usage; agents: AgentInfo[] }) {
  const info = agents.find((a) => a.name === u.who)
  return (
    <div className="rounded-lg border border-line bg-bg/50 p-3">
      <div className="mb-1.5 flex items-center gap-2">
        {info && <Avatar name={u.who} slot={slotOf(agents, u.who)} size="sm" />}
        <span className="font-medium">{u.who}</span>
        <span className="text-xs text-faint">{agentBadge(info)}</span>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 text-[13px]">
        <dt className="text-muted">Calls</dt><dd>{u.calls}{u.repairs ? ` (${u.repairs} retried)` : ''}</dd>
        <dt className="text-muted">Time</dt><dd>{seconds(u.wallS)}</dd>
        <dt className="text-muted">Input tokens</dt><dd>{num(u.input)} uncached{u.cached !== null ? `, ${num(u.cached)} cached` : ''}</dd>
        <dt className="text-muted">Output tokens</dt><dd>{num(u.output)}{u.partialTokens ? ' (partial: some calls report none)' : ''}</dd>
        <dt className="text-muted">Cost</dt><dd>{costText(u)}</dd>
        <dt className="text-muted">Tool calls</dt><dd>{num(u.tools)}</dd>
      </dl>
    </div>
  )
}

export function DetailsPanel({ detail, onClose }: { detail: SessionDetail; onClose?: () => void }) {
  const decisions = detail.items.filter((i) => i.kind === 'decision' && !i.withdrawn && !i.merged_into)
  const questions = detail.items.filter((i) => i.kind === 'question' && !i.withdrawn && !i.merged_into)
  const open = detail.items.filter((i) => i.open)
  const used = perAgent(detail.call_records)
  const all = aggregate(detail.call_records)
  const budget = detail.budget
  return (
    <aside aria-label="Session details" className="flex h-full flex-col overflow-y-auto border-l border-line bg-panel/60">
      <div className="flex items-center justify-between px-4 py-3">
        <h2 className="text-sm font-semibold">Details</h2>
        {onClose && <button type="button" className="text-sm text-muted hover:text-ink" onClick={onClose} aria-label="Close details">Close</button>}
      </div>
      <div className="space-y-3 px-3 pb-6">
        <Panel title="Status" defaultOpen>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
            <dt className="text-muted">State</dt><dd>{detail.run_state.replace('_', ' ')}</dd>
            <dt className="text-muted">Mode</dt><dd>{detail.mode}</dd>
            <dt className="text-muted">Round</dt><dd>{detail.round} of at most {num(detail.max_rounds)}</dd>
            <dt className="text-muted">Engine time</dt><dd>{seconds(detail.elapsed_s)}</dd>
            <dt className="text-muted">Repository</dt><dd className="break-all">{detail.repo ?? 'none: no files are read'}</dd>
            <dt className="text-muted">Shared context</dt><dd>{detail.has_context ? `${num(detail.context_chars)} characters given to both agents` : 'none'}</dd>
          </dl>
          {detail.status === 'finalized' && (
            <div className="mt-3 rounded-lg bg-accent-soft p-3">
              <p className="font-medium">Completion reason: <span className="font-mono text-[13px]">{detail.stop_reason ?? 'unknown'}</span></p>
              {reasonGloss(detail.stop_reason) && <p className="mt-1 text-[13px] text-muted">{reasonGloss(detail.stop_reason)}</p>}
              {detail.early_stop && (
                <p className="mt-1 text-[13px] text-muted">Early stop. About {num(detail.tokens_saved_estimate)} tokens were saved <i>(an estimate from this session's average later call, not a measurement)</i>.</p>
              )}
            </div>
          )}
        </Panel>

        <Panel title="Unresolved disagreements" badge={<Pill tone={open.length ? 'warn' : 'neutral'}>{open.length}</Pill>} defaultOpen={open.length > 0}>
          {open.length === 0 ? <p className="text-muted">Nothing is waiting on you or in dispute.</p> : (
            <div className="space-y-2">{open.map((i) => <ItemCard key={i.id} item={i} />)}</div>
          )}
        </Panel>

        <Panel title="Decision log" badge={<Pill>{decisions.length}</Pill>}>
          {decisions.length === 0 ? <p className="text-muted">No decisions yet.</p> : (
            <div className="space-y-2">{decisions.map((i) => <ItemCard key={i.id} item={i} />)}</div>
          )}
          {questions.length > 0 && (
            <div className="mt-4">
              <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-faint">Questions for you</h4>
              <ul className="space-y-1.5">{questions.map((q) => <li key={q.id}><code className="mr-1.5 text-xs">{q.id}</code>{q.text}</li>)}</ul>
            </div>
          )}
        </Panel>

        <Panel title="Usage" badge={<Pill>{all.calls} calls</Pill>}>
          {detail.call_records.length === 0 ? <p className="text-muted">No calls yet.</p> : (
            <div className="space-y-2">
              {used.map((u) => <UsageRow key={u.who} u={u} agents={detail.agents} />)}
              <UsageRow u={all} agents={detail.agents} />
            </div>
          )}
          {budget && (
            <p className="mt-3 text-[13px] text-muted">
              Budget: {all.calls} of {budget.max_model_calls} calls, {seconds(detail.elapsed_s)} of {seconds(budget.max_elapsed_seconds)}
              {budget.max_cost_usd !== null ? `, cost limit $${budget.max_cost_usd}` : ''}{budget.max_total_tokens !== null ? `, token limit ${num(budget.max_total_tokens)}` : ''}.
              {detail.limits && detail.limits.length > 0 ? ' Cost and token limits are checked after each call and can be overshot.' : ''}
            </p>
          )}
          <p className="mt-2 text-[12px] text-faint">Costs are list-price estimates reported by the Claude CLI. Codex reports no cost, so it shows n/a. Values a CLI does not report are never counted as zero.</p>
        </Panel>

        <Panel title="Participants">
          <ul className="space-y-2">
            {detail.agents.map((a) => (
              <li key={a.name} className="flex items-center gap-2">
                <Avatar name={a.name} slot={slotOf(detail.agents, a.name)} size="sm" />
                <span className="font-medium">{a.name}</span>
                <span className={cx('text-xs text-faint')}>{agentBadge(a)}</span>
              </li>
            ))}
          </ul>
        </Panel>
      </div>
    </aside>
  )
}
