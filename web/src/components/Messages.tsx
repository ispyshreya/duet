import { useState, type ReactNode } from 'react'
import { snippet, stepLabel } from '../lib/format'
import type { AgentInfo, AgentMessage, Item } from '../lib/types'
import { Avatar, SLOT, agentBadge, slotOf } from './Agents'
import { Markdown } from './Markdown'
import { Chip, cx } from './ui'

type Rec = Record<string, unknown>
const arr = (v: unknown): Rec[] => (Array.isArray(v) ? (v as Rec[]) : [])
const str = (v: unknown): string => (typeof v === 'string' ? v : '')

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-4 first:mt-0">
      <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-faint">{title}</h4>
      {children}
    </section>
  )
}

/** A reference to a decision by id, with what it says, so the message reads on its own. */
function Ref({ id, items }: { id: string; items: Map<string, Item> }) {
  const item = items.get(id)
  return (
    <span className="inline-flex flex-wrap items-baseline gap-1.5">
      <code className="rounded-md border border-line bg-panel px-1.5 py-0.5 font-mono text-[11px]">{id}</code>
      {item && <span className="text-sm text-muted">{snippet(item.text, 110)}</span>}
    </span>
  )
}

function ItemChips({ item }: { item: Rec }) {
  const citations = (item.citations as string[] | undefined) ?? []
  return (
    <div className="mt-1 flex flex-wrap gap-1.5">
      {typeof item.basis === 'string' && <Chip title="How this claim is grounded">{item.basis}</Chip>}
      {typeof item.impact === 'number' && <Chip title="Expected effect on your goal, 5 is highest">impact {item.impact}/5</Chip>}
      {typeof item.timing === 'string' && <Chip>{item.timing}</Chip>}
      {citations.map((c) => (
        <Chip key={c} title="Cited lines in the repository"><span className="font-mono">{c}</span></Chip>
      ))}
    </div>
  )
}

function Proposal({ c }: { c: Rec }) {
  const items = arr(c.items)
  const questions = arr(c.questions)
  return (
    <>
      {str(c.interpretation) && <p className="text-sm italic text-muted">{str(c.interpretation)}</p>}
      {str(c.summary) && <div className="mt-2"><Markdown>{str(c.summary)}</Markdown></div>}
      {items.length > 0 && (
        <Section title={`Proposed decisions (${items.length})`}>
          <ol className="space-y-3">
            {items.map((item, i) => (
              <li key={i} className="rounded-xl border border-line bg-bg/60 px-3.5 py-2.5">
                <Markdown>{str(item.text)}</Markdown>
                <ItemChips item={item} />
                {str(item.impact_reason) && <p className="mt-1.5 text-xs text-muted">Why it matters: {str(item.impact_reason)}</p>}
              </li>
            ))}
          </ol>
        </Section>
      )}
      {questions.length > 0 && (
        <Section title="Questions for you">
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {questions.map((q, i) => (
              <li key={i}>{str(q.question)}<span className="text-muted"> — {str(q.changes_plan)}</span></li>
            ))}
          </ul>
        </Section>
      )}
    </>
  )
}

function Critique({ c, items }: { c: Rec; items: Map<string, Item> }) {
  const accept = arr(c.accept), object = arr(c.object), replace = arr(c.replace), added = arr(c.new), asks = arr(c.user_questions)
  const quiet = c.no_new_objections === true
  return (
    <>
      {accept.length > 0 && (
        <Section title="Agrees">
          <ul className="space-y-2">
            {accept.map((a, i) => (
              <li key={i}>
                <Ref id={str(a.item_id)} items={items} />
                {str(a.addition) && <p className="mt-1 text-sm">Adds: {str(a.addition)}</p>}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {object.length > 0 && (
        <Section title="Objects">
          <ul className="space-y-2.5">
            {object.map((o, i) => (
              <li key={i} className="border-l-2 border-bad/60 pl-3">
                <Ref id={str(o.item_id)} items={items} />
                <p className="mt-1 text-sm">{str(o.reason)}</p>
                {o.needs_user === true && <p className="mt-1 text-xs text-warn">Only you can settle this one.</p>}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {replace.length > 0 && (
        <Section title="Proposes a replacement">
          <ul className="space-y-2.5">
            {replace.map((r, i) => (
              <li key={i} className="border-l-2 border-warn/60 pl-3">
                <Ref id={str(r.item_id)} items={items} />
                <div className="mt-1 text-sm"><Markdown>{str(r.text)}</Markdown></div>
                <p className="text-sm text-muted">Because: {str(r.reason)}</p>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {added.length > 0 && (
        <Section title="New decisions">
          <ul className="space-y-2">{added.map((n, i) => <li key={i}><Markdown>{str(n.text)}</Markdown><ItemChips item={n} /></li>)}</ul>
        </Section>
      )}
      {asks.length > 0 && (
        <Section title="Questions for you">
          <ul className="list-disc pl-5 text-sm">{asks.map((q, i) => <li key={i}>{str(q.question)}</li>)}</ul>
        </Section>
      )}
      {str(c.note) && <Section title="Note for you"><p className="text-sm">{str(c.note)}</p></Section>}
      {quiet && <p className="mt-3 text-sm text-muted">Nothing new to object to.</p>}
      {!accept.length && !object.length && !replace.length && !added.length && !asks.length && !quiet && !str(c.note) && (
        <p className="text-sm text-muted">Nothing to review in this step.</p>
      )}
    </>
  )
}

const ACTION: Record<string, string> = { concede: 'Concedes', revise: 'Revises', maintain: 'Maintains' }

function Revision({ c, items }: { c: Rec; items: Map<string, Item> }) {
  return (
    <ul className="space-y-3">
      {arr(c.responses).map((r, i) => (
        <li key={i}>
          <div className="flex flex-wrap items-center gap-2"><span className="text-sm font-medium">{ACTION[str(r.action)] ?? str(r.action)}</span><Ref id={str(r.item_id)} items={items} /></div>
          {str(r.text) && <div className="mt-1"><Markdown>{str(r.text)}</Markdown></div>}
          <p className="mt-1 text-sm text-muted">{str(r.reason)}</p>
        </li>
      ))}
    </ul>
  )
}

function Summary({ c }: { c: Rec }) {
  return (
    <>
      {str(c.recommendation) && <Markdown>{str(c.recommendation)}</Markdown>}
      {arr(c.priorities).length > 0 && (
        <Section title="Priorities">
          <ol className="list-decimal space-y-1 pl-5 text-sm">{arr(c.priorities).map((p, i) => <li key={i}><b>{str(p.title)}</b> — {str(p.reason)}</li>)}</ol>
        </Section>
      )}
      {arr(c.plan).length > 0 && (
        <Section title="Plan"><ul className="space-y-1 text-sm">{arr(c.plan).map((p, i) => <li key={i}><b>{str(p.when)}:</b> {str(p.action)}</li>)}</ul></Section>
      )}
    </>
  )
}

function Raw({ content }: { content: Rec }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="mt-3">
      <button type="button" className="text-xs text-faint underline-offset-2 hover:underline" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? 'Hide' : 'Show'} the raw structured answer
      </button>
      {open && <pre className="mt-2 max-h-72 overflow-auto rounded-lg border border-line bg-panel p-3 font-mono text-xs">{JSON.stringify(content, null, 1)}</pre>}
    </div>
  )
}

export function MessageCard({ message, agents, items }: { message: AgentMessage; agents: AgentInfo[]; items: Map<string, Item> }) {
  const slot = slotOf(agents, message.agent)
  const info = agents.find((a) => a.name === message.agent)
  const c = message.content
  return (
    <article className="flex gap-3" aria-label={`${message.agent}, ${stepLabel(message.step)}, round ${message.round}`}>
      <Avatar name={message.agent} slot={slot} />
      <div className="min-w-0 flex-1">
        <header className="mb-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span className={cx('text-sm font-semibold', SLOT[slot].text)}>{message.agent}</span>
          <span className="text-xs text-faint">{agentBadge(info)}</span>
          <span className="text-xs text-faint">· {stepLabel(message.step)}</span>
          {message.repair && <Chip title="The first answer was malformed, so this is the one retry">retry</Chip>}
          {message.wall_s !== null && <span className="text-xs text-faint">· {message.wall_s.toFixed(1)} s</span>}
        </header>
        <div className={cx('rounded-2xl rounded-tl-md border px-4 py-3', SLOT[slot].ring, 'bg-surface')}>
          {message.error ? (
            <p className="text-sm text-bad"><b>This call failed</b> ({message.error.kind}): {message.error.message}</p>
          ) : c === null ? (
            <p className="text-sm text-muted">No readable answer was recorded.</p>
          ) : message.step === 'propose' ? (
            <Proposal c={c} />
          ) : message.step === 'revise' ? (
            <Revision c={c} items={items} />
          ) : message.step === 'synthesis' ? (
            <Summary c={c} />
          ) : (
            <Critique c={c} items={items} />
          )}
          {c !== null && <Raw content={c} />}
        </div>
      </div>
    </article>
  )
}

export function Thinking({ name, step, agents }: { name: string; step: string; agents: AgentInfo[] }) {
  const slot = slotOf(agents, name)
  return (
    <div className="flex items-center gap-3" role="status" aria-label={`${name} is working on the ${stepLabel(step).toLowerCase()}`}>
      <Avatar name={name} slot={slot} />
      <div className={cx('rounded-2xl rounded-tl-md border border-dashed px-4 py-2.5 text-sm text-muted', SLOT[slot].ring)}>
        <span className={cx('font-medium', SLOT[slot].text)}>{name}</span> is working on the {stepLabel(step).toLowerCase()}
        <span className="dots ml-2 text-muted" aria-hidden><span /><span /><span /></span>
      </div>
    </div>
  )
}
