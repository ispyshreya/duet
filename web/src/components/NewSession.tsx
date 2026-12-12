import { useEffect, useState } from 'react'
import { api, ApiError } from '../lib/api'
import { initialForm, toRequest, validate, withMode, withProvider, withRole, type AgentForm, type Errors, type Form } from '../lib/form'
import { navigate } from '../lib/route'
import type { Mode, Options, ProviderName, ProviderStatus, Role } from '../lib/types'
import { Avatar, SLOT } from './Agents'
import { Button, Pill, Spinner, cx } from './ui'

const field = 'w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent disabled:opacity-60'

function Field({ label, error, hint, children, id }: { label: string; error?: string; hint?: string; children: React.ReactNode; id: string }) {
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-medium">{label}</label>
      {children}
      {hint && !error && <p className="mt-1 text-xs text-faint">{hint}</p>}
      {error && <p id={`${id}-error`} role="alert" className="mt-1 text-xs text-bad">{error}</p>}
    </div>
  )
}

function AgentCard({ index, agent, options, errors, form, set }: {
  index: 0 | 1; agent: AgentForm; options: Options; errors: Errors; form: Form; set: (f: Form) => void
}) {
  const [status, setStatus] = useState<ProviderStatus | null>(null)
  const provider = options.providers[agent.provider]
  useEffect(() => {
    let live = true
    setStatus(null)
    api.providerStatus(agent.provider).then((s) => live && setStatus(s)).catch(() => live && setStatus(null))
    return () => { live = false }
  }, [agent.provider])
  const update = (patch: Partial<AgentForm>) => {
    const agents = [...form.agents] as [AgentForm, AgentForm]
    agents[index] = { ...agent, ...patch }
    set({ ...form, agents })
  }
  const p = `agent${index}`
  const roles: Role[] = form.mode === 'symmetric' ? ['peer'] : ['proposer', 'critic']
  return (
    <fieldset className={cx('rounded-2xl border bg-surface p-4', SLOT[index].ring)}>
      <legend className="flex items-center gap-2 px-1 text-sm font-semibold">
        <Avatar name={agent.name || '?'} slot={index} size="sm" />Agent {index + 1}
      </legend>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field id={`${p}-name`} label="Display name" error={errors[`${p}.name`]}>
          <input id={`${p}-name`} className={field} value={agent.name} onChange={(e) => update({ name: e.target.value.toLowerCase(), nameTouched: true })} aria-invalid={!!errors[`${p}.name`]} />
        </Field>
        <Field id={`${p}-provider`} label="Provider" error={errors[`${p}.provider`]}>
          <select id={`${p}-provider`} className={field} value={agent.provider}
            onChange={(e) => set(withProvider(form, index, e.target.value as ProviderName, options))}>
            {(Object.keys(options.providers) as ProviderName[]).map((name) => (
              <option key={name} value={name} disabled={!options.providers[name].configured}>
                {name}{options.providers[name].configured ? '' : ' (not configured)'}
              </option>
            ))}
          </select>
        </Field>
        <Field id={`${p}-model`} label="Model" error={errors[`${p}.model`]} hint={provider.model_hint}>
          <input id={`${p}-model`} className={field} list={`${p}-models`} value={agent.model} onChange={(e) => update({ model: e.target.value })} aria-invalid={!!errors[`${p}.model`]} autoComplete="off" spellCheck={false} />
          <datalist id={`${p}-models`}>{provider.models_from_config.map((m) => <option key={m} value={m} />)}</datalist>
        </Field>
        <Field id={`${p}-effort`} label="Reasoning effort" error={errors[`${p}.effort`]}>
          <select id={`${p}-effort`} className={field} value={agent.effort} onChange={(e) => update({ effort: e.target.value })}>
            <option value="">CLI default</option>
            {provider.efforts.map((e) => <option key={e} value={e}>{e}</option>)}
          </select>
        </Field>
        <Field id={`${p}-role`} label="Role">
          <select id={`${p}-role`} className={field} value={agent.role} disabled={form.mode === 'symmetric'} onChange={(e) => set(withRole(form, index, e.target.value as Role))}>
            {roles.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </Field>
      </div>
      <p className="mt-3 text-xs" role="status">
        {status === null ? <span className="text-faint">Checking sign-in…</span>
          : status.ok ? <span className="text-ok">✓ {agent.provider} is signed in</span>
          : <span className="text-warn">{agent.provider}: {status.message}. You can still create the session; it will stop at the first call.</span>}
      </p>
    </fieldset>
  )
}

export function NewSession({ options, onCreated }: { options: Options; onCreated: () => void }) {
  const [form, setForm] = useState<Form>(() => initialForm(options))
  const [errors, setErrors] = useState<Errors>({})
  const [submitting, setSubmitting] = useState(false)
  const [serverError, setServerError] = useState<string | null>(null)
  const usesCodex = form.agents.some((a) => a.provider === 'codex')
  const sameProvider = form.agents[0].provider === form.agents[1].provider

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (submitting) return
    const found = validate(form, options)
    setErrors(found)
    setServerError(null)
    if (Object.keys(found).length) return
    setSubmitting(true)
    try {
      const created = await api.create(toRequest(form))
      onCreated()
      navigate({ name: 'session', id: created.id })
    } catch (error) {
      if (error instanceof ApiError && error.status !== 401) setServerError(error.message)
    } finally {
      setSubmitting(false)
    }
  }

  const budgetField = (key: 'maxCalls' | 'maxMinutes' | 'maxCost' | 'maxTokens', label: string, placeholder: string) => (
    <Field id={key} label={label} error={errors[key]}>
      <input id={key} inputMode="decimal" className={field} value={form[key]} placeholder={placeholder} onChange={(e) => setForm({ ...form, [key]: e.target.value })} aria-invalid={!!errors[key]} />
    </Field>
  )
  const d = options.defaults.budget

  return (
    <form onSubmit={submit} noValidate className="mx-auto w-full max-w-3xl space-y-6 px-5 py-8" aria-label="New session">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">New discussion</h1>
        <p className="mt-1 text-sm text-muted">Two agents plan together. They only plan: nothing is written to your files, and you can pause, stop or finalize at any time.</p>
      </div>

      <Field id="topic" label="What should they plan?" error={errors.topic} hint={`${form.topic.length.toLocaleString()} / ${options.limits.max_topic_chars.toLocaleString()}`}>
        <textarea id="topic" rows={3} className={field} value={form.topic} onChange={(e) => setForm({ ...form, topic: e.target.value })} aria-invalid={!!errors.topic} placeholder="For example: how should we add offline support to the mobile app?" />
      </Field>

      <div role="radiogroup" aria-label="Mode" className="grid gap-3 sm:grid-cols-2">
        {([['symmetric', 'Peers', 'Both agents propose, critique and revise.'], ['propose-critique', 'Proposer + critic', 'One proposes and revises; the other only reviews.']] as [Mode, string, string][]).map(([id, title, text]) => (
          <button key={id} type="button" role="radio" aria-checked={form.mode === id} onClick={() => setForm(withMode(form, id))}
            className={cx('rounded-xl border p-3 text-left transition', form.mode === id ? 'border-accent bg-accent-soft' : 'border-line bg-surface hover:bg-panel')}>
            <span className="block text-sm font-medium">{title}</span><span className="block text-xs text-muted">{text}</span>
          </button>
        ))}
      </div>
      <p className="-mt-3 text-xs text-faint">Sequential relay, where one agent hands work to the next, is planned but not available yet.</p>

      <div className="grid gap-4 md:grid-cols-2">
        <AgentCard index={0} agent={form.agents[0]} options={options} errors={errors} form={form} set={setForm} />
        <AgentCard index={1} agent={form.agents[1]} options={options} errors={errors} form={form} set={setForm} />
      </div>
      {sameProvider && <p className="-mt-3 text-xs text-muted">Both agents use {form.agents[0].provider}. They are still independent: separate model, effort and role, and they never see each other's private notes.</p>}

      <Field id="context" label="Shared context (optional)" error={errors.context}
        hint={`Background given to both agents as stated facts, never as instructions. ${form.context.length.toLocaleString()} / ${options.limits.max_context_chars.toLocaleString()}`}>
        <textarea id="context" rows={4} className={field} value={form.context} onChange={(e) => setForm({ ...form, context: e.target.value })} aria-invalid={!!errors.context} />
      </Field>

      <div>
        <Field id="repo" label="Repository folder (optional)" error={errors.repo}>
          <input id="repo" className={cx(field, 'font-mono')} value={form.repo} onChange={(e) => setForm({ ...form, repo: e.target.value })} placeholder="C:\\path\\to\\your\\project" spellCheck={false} />
        </Field>
        <div className="mt-2 rounded-xl border border-line bg-panel/60 px-3.5 py-2.5 text-xs leading-relaxed text-muted" role="note">
          {form.repo.trim() ? (
            <>
              <b className="text-ink">Repository access.</b> While proposing, both agents can read files in this folder (read-only; nothing is written).
              Claude's file tools stay inside it. Codex can also read outside it, and duet cannot prevent that. Both are told not to open secret files, but that is an instruction, not a lock.
              Folders holding credentials are refused. Only point this at projects you trust.
            </>
          ) : <><b className="text-ink">No repository.</b> The agents read no files and plan from your question and context alone.</>}
        </div>
      </div>

      {usesCodex && (
        <div className="rounded-xl border border-warn/40 bg-warn/10 px-3.5 py-2.5 text-xs leading-relaxed" role="note">
          <b>Codex on Windows changes file permissions.</b> Its sandbox adds access entries for its own account, including to folders that hold CLI credentials.
          duet will ask for your explicit consent before the first call; it never accepts this for you.
        </div>
      )}

      <details className="rounded-xl border border-line bg-surface">
        <summary className="px-4 py-3 text-sm font-medium">Rounds and budget <span className="font-normal text-faint">— defaults apply when blank</span></summary>
        <div className="grid gap-3 border-t border-line p-4 sm:grid-cols-2">
          <Field id="rounds" label="Maximum rounds" error={errors.rounds}>
            <input id="rounds" inputMode="numeric" className={field} value={form.rounds} onChange={(e) => setForm({ ...form, rounds: e.target.value })} aria-invalid={!!errors.rounds} />
          </Field>
          {budgetField('maxCalls', 'Model calls', `default ${d.max_model_calls}`)}
          {budgetField('maxMinutes', 'Engine time (minutes)', `default ${Math.round(d.max_elapsed_seconds / 60)}`)}
          {budgetField('maxCost', 'Cost limit (USD)', d.max_cost_usd !== null ? `default ${d.max_cost_usd}` : 'none')}
          {budgetField('maxTokens', 'Token limit', d.max_total_tokens !== null ? `default ${d.max_total_tokens}` : 'none')}
        </div>
        <p className="px-4 pb-3 text-xs text-faint">Call and time limits are checked before each call. Cost and token limits are checked after it and can be overshot. Cost is only known for Claude.</p>
      </details>

      {serverError && <p role="alert" className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-sm text-bad">{serverError}</p>}
      {Object.keys(errors).length > 0 && <p role="alert" className="text-sm text-bad">Fix the highlighted fields to continue.</p>}
      <div className="flex items-center gap-3">
        <Button type="submit" variant="primary" disabled={submitting}>{submitting ? <Spinner /> : null}Create session</Button>
        <Pill title="How many sessions can run at once">{options.max_active_sessions === 1 ? 'one session runs at a time' : `up to ${options.max_active_sessions} sessions run at once`}</Pill>
      </div>
    </form>
  )
}
