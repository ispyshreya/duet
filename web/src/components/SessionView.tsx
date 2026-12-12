import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMessages } from '../hooks/useData'
import { useSessionStream, type Connection } from '../hooks/useSessionStream'
import { reasonGloss, isBusy } from '../lib/actions'
import { api, ApiError } from '../lib/api'
import { STEP_ROUND_TITLE, shorten } from '../lib/format'
import type { Action, AgentMessage, ConsentStatus, Item, Message } from '../lib/types'
import { ConsentDialog } from './ConsentDialog'
import { ControlBar } from './ControlBar'
import { DeliverableView } from './DeliverableView'
import { DetailsPanel } from './DetailsPanel'
import { MessageCard, Thinking } from './Messages'
import { Button, Icon, PATHS, Pill, StatePill, cx } from './ui'

const GUARD: Record<Connection, string | null> = {
  connecting: null, live: null, ended: null, unauthorized: null, missing: null,
  reconnecting: 'Connection lost. Reconnecting… what you see is the last known state.',
}

function Divider({ round, step }: { round: number; step: string }) {
  return (
    <div className="flex items-center gap-3 py-1 text-xs font-medium uppercase tracking-wide text-faint" role="separator">
      <span className="h-px flex-1 bg-line" />Round {round} · {STEP_ROUND_TITLE[step] ?? step}<span className="h-px flex-1 bg-line" />
    </div>
  )
}

function SystemNote({ text }: { text: string }) {
  return <p className="text-center text-xs text-faint">{text}</p>
}

interface Props {
  id: string
  onChanged: () => void
  onUnauthorized: () => void
  panelOpen: boolean
  onPanel: (open: boolean) => void
}

export function SessionView({ id, onChanged, onUnauthorized, panelOpen, onPanel }: Props) {
  const { detail, connection } = useSessionStream(id, { onUnauthorized })
  const { messages, loaded } = useMessages(id, detail?.calls, detail?.run_state)
  const [tab, setTab] = useState<'conversation' | 'deliverable'>('conversation')
  const [pending, setPending] = useState<Action | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [consent, setConsent] = useState<ConsentStatus | null>(null)
  const [consentBusy, setConsentBusy] = useState(false)
  const [consentError, setConsentError] = useState<string | null>(null)
  const [afterConsent, setAfterConsent] = useState<Action | null>(null)
  const lastRun = useRef<string | undefined>(undefined)
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => { setTab('conversation'); setNotice(null) }, [id])
  useEffect(() => {
    if (detail && detail.run_state !== lastRun.current) { lastRun.current = detail.run_state; onChanged() }
  }, [detail, onChanged])
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: 'end' }) }, [messages.length, detail?.worker.phase])

  const items = useMemo(() => new Map<string, Item>((detail?.items ?? []).map((i) => [i.id, i])), [detail?.items])

  const perform = useCallback(async (action: Action) => {
    setPending(action)
    setNotice(null)
    try {
      await api.act(id, action)
    } catch (error) {
      if (error instanceof ApiError && error.code === 'consent_required') {
        setAfterConsent(action)
        setConsent({ required: true, repo: (error.body.repo as string | null) ?? null, warning: (error.body.warning as string | null) ?? '' })
      } else if (error instanceof ApiError && error.status !== 401) {
        setNotice(error.message)
      }
    } finally {
      setPending(null)
      onChanged()
    }
  }, [id, onChanged])

  const inflight = useRef(false)
  const request = useCallback(async (action: Action) => {
    if (pending || inflight.current) return
    inflight.current = true
    try {
    if (action === 'start' || action === 'resume') {
      try {
        const status = await api.consent(id)
        if (status.required) {
          setAfterConsent(action)
          setConsent(status)
          return
        }
      } catch { /* the action itself reports any problem */ }
    }
      await perform(action)
    } finally {
      inflight.current = false
    }
  }, [id, pending, perform])

  const allow = async () => {
    setConsentBusy(true)
    setConsentError(null)
    try {
      await api.giveConsent(id)
      const next = afterConsent
      setConsent(null)
      setAfterConsent(null)
      if (next) await perform(next)
    } catch (error) {
      if (error instanceof ApiError && error.status !== 401) setConsentError(error.message)
    } finally {
      setConsentBusy(false)
    }
  }

  if (!detail) {
    return (
      <div className="grid flex-1 place-items-center p-6 text-center text-sm text-muted" role="status">
        {connection === 'missing' ? 'This session does not exist (it may have been removed).'
          : connection === 'unauthorized' ? ''
          : connection === 'reconnecting' ? 'Connection lost. Reconnecting…'
          : 'Loading session…'}
      </div>
    )
  }

  const agents = detail.agents
  const showThinking = isBusy(detail.run_state) && detail.worker.phase === 'running'
  const waiting = showThinking ? (detail.worker.waiting_on ?? []) : []
  const hasDeliverable = detail.has_deliverable

  const rows: React.ReactNode[] = []
  let last = ''
  messages.forEach((m: Message) => {
    if (m.kind === 'system') { rows.push(<SystemNote key={`s${m.index}`} text={m.text} />); return }
    const key = `${m.round}/${m.step}`
    if (key !== last) { rows.push(<Divider key={`d${key}-${m.index}`} round={m.round} step={m.step} />); last = key }
    rows.push(<MessageCard key={`m${m.index}`} message={m as AgentMessage} agents={agents} items={items} />)
  })

  return (
    <div className="flex min-h-0 flex-1">
      <section className="flex min-w-0 flex-1 flex-col" aria-label="Conversation">
        <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line px-5 py-3">
          <div className="min-w-0">
            <h1 className="truncate text-[15px] font-semibold" title={detail.topic}>{shorten(detail.topic, 110)}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <StatePill state={detail.run_state} />
              {!detail.controllable && <Pill title="Made with the command line">CLI · read-only</Pill>}
              {detail.status === 'finalized' && detail.stop_reason && <Pill tone="done" title={reasonGloss(detail.stop_reason)}>{detail.stop_reason}</Pill>}
              <span className="text-xs text-faint">{detail.mode === 'symmetric' ? 'Peers' : 'Proposer + critic'} · round {detail.round}{detail.max_rounds ? ` of ${detail.max_rounds}` : ''}</span>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <ControlBar runState={detail.run_state} controllable={detail.controllable} pending={pending} onAction={(a) => void request(a)} />
            <Button variant="ghost" aria-pressed={panelOpen} aria-label="Toggle details" onClick={() => onPanel(!panelOpen)}><Icon d={PATHS.panel} />Details</Button>
          </div>
        </header>

        {(hasDeliverable || detail.status === 'finalized') && (
          <div className="flex gap-1 border-b border-line px-5" role="tablist">
            {(['conversation', 'deliverable'] as const).map((t) => (
              <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
                className={cx('-mb-px border-b-2 px-3 py-2 text-sm font-medium', tab === t ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink')}>
                {t === 'conversation' ? 'Conversation' : 'Deliverable'}
              </button>
            ))}
          </div>
        )}

        {GUARD[connection] && <div role="status" className="border-b border-warn/30 bg-warn/10 px-5 py-2 text-sm text-warn">{GUARD[connection]}</div>}
        {notice && <div role="alert" className="flex items-center justify-between border-b border-bad/30 bg-bad/10 px-5 py-2 text-sm text-bad">{notice}<button type="button" onClick={() => setNotice(null)} aria-label="Dismiss">✕</button></div>}

        <div className="min-h-0 flex-1 overflow-y-auto">
          {tab === 'deliverable' ? <DeliverableView detail={detail} /> : (
            <div className="mx-auto w-full max-w-3xl space-y-5 px-5 py-6" role="log" aria-live="polite" aria-label="Discussion">
              <div className="rounded-2xl border border-line bg-surface px-4 py-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-faint">The question</p>
                <p className="mt-1 whitespace-pre-wrap text-sm">{detail.topic}</p>
                {detail.has_context && <p className="mt-2 text-xs text-muted">Shared background ({detail.context_chars.toLocaleString()} characters) was given to both agents as stated facts.</p>}
              </div>
              {!loaded && messages.length === 0 && detail.calls > 0 && <p className="text-center text-sm text-muted" role="status">Loading the conversation…</p>}
              {detail.run_state === 'not_started' && (
                <p className="py-6 text-center text-sm text-muted">Nothing has run yet. Start the discussion when you are ready.</p>
              )}
              {rows}
              {waiting.map((name) => <Thinking key={name} name={name} step={detail.worker.step ?? detail.step} agents={agents} />)}
              {detail.run_state === 'pausing' && <SystemNote text="Pausing: the step in progress will finish first." />}
              {detail.last_error && detail.run_state === 'error' && (
                <div role="alert" className="rounded-2xl border border-bad/40 bg-bad/8 px-4 py-3 text-sm">
                  <p className="font-medium text-bad">A call failed: {detail.last_error.provider} ({detail.last_error.kind})</p>
                  <p className="mt-1 text-muted">{detail.last_error.message}</p>
                  <p className="mt-1 text-muted">Nothing was lost. Resume retries only what failed, or finalize to wrap up from what exists.</p>
                </div>
              )}
              {(detail.run_state === 'paused' || detail.run_state === 'stopped' || detail.run_state === 'interrupted') && (
                <p className="text-center text-sm text-muted">
                  {detail.run_state === 'paused' && 'Paused after a finished step. Resume continues from here.'}
                  {detail.run_state === 'stopped' && 'Stopped immediately. Calls in progress were discarded; completed work is saved.'}
                  {detail.run_state === 'interrupted' && 'The worker ended unexpectedly. Completed work is saved; resume continues from it.'}
                </p>
              )}
              {detail.status === 'finalized' && (
                <div className="rounded-2xl border border-accent/30 bg-accent-soft px-4 py-3 text-sm">
                  <p className="font-medium">Finalized — {detail.stop_reason}</p>
                  {reasonGloss(detail.stop_reason) && <p className="mt-1 text-muted">{reasonGloss(detail.stop_reason)}</p>}
                  {detail.unresolved > 0 && <p className="mt-1">{detail.unresolved} point(s) remain unresolved; they are kept in the deliverable.</p>}
                  {hasDeliverable && <Button variant="primary" className="mt-3" onClick={() => setTab('deliverable')}>Open the deliverable</Button>}
                </div>
              )}
              <div ref={bottom} />
            </div>
          )}
        </div>
      </section>
      {panelOpen && (
        <>
          <button type="button" aria-label="Close details backdrop" tabIndex={-1} className="fixed inset-0 z-30 bg-black/30 lg:hidden" onClick={() => onPanel(false)} />
          <div className="fixed inset-y-0 right-0 z-30 w-[min(24rem,92vw)] bg-bg lg:static lg:z-auto lg:w-[22rem] lg:shrink-0 xl:w-[26rem]">
            <DetailsPanel detail={detail} onClose={() => onPanel(false)} />
          </div>
        </>
      )}
      {consent?.required && (
        <ConsentDialog warning={consent.warning ?? ''} repo={consent.repo} busy={consentBusy} error={consentError}
          onCancel={() => { setConsent(null); setAfterConsent(null) }} onAllow={() => void allow()} />
      )}
    </div>
  )
}
