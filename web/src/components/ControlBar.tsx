import { useState } from 'react'
import { ACTION_HELP, ACTION_LABEL, actionStates, isBusy } from '../lib/actions'
import type { Action, RunState } from '../lib/types'
import { Button, Icon, PATHS, Spinner } from './ui'

const ICON: Record<Action, string> = { start: PATHS.play, pause: PATHS.pause, resume: PATHS.play, stop: PATHS.stop, finalize: PATHS.flag }

interface Props {
  runState: RunState
  controllable: boolean
  pending: Action | null
  onAction: (a: Action) => void
}

/** Only the controls that apply to the current lifecycle state. Pausing waits for the step; stopping is
 *  immediate and asks first. While a request is in flight every control is disabled, so nothing is sent twice. */
export function ControlBar({ runState, controllable, pending, onAction }: Props) {
  const [confirmStop, setConfirmStop] = useState(false)
  const [confirmFinalize, setConfirmFinalize] = useState(false)
  const states = actionStates(runState, controllable)
  const disabled = (a: Action) => !states[a].enabled || pending !== null
  const button = (a: Action, primary = false) => (
    <Button
      key={a}
      variant={a === 'stop' ? 'danger' : primary ? 'primary' : 'secondary'}
      disabled={disabled(a)}
      title={states[a].enabled ? ACTION_HELP[a] : states[a].why}
      onClick={() => {
        if (a === 'stop') setConfirmStop(true)
        else if (a === 'finalize') setConfirmFinalize(true)
        else onAction(a)
      }}
    >
      {pending === a ? <Spinner /> : <Icon d={ICON[a]} />}
      {ACTION_LABEL[a]}
    </Button>
  )

  if (!controllable) {
    return <span className="text-xs text-faint" title={states.start.why}>Read-only</span>
  }
  if (runState === 'finalized') return null

  const shown: Action[] =
    runState === 'not_started' ? ['start', 'finalize']
    : isBusy(runState) ? ['pause', 'stop', 'finalize']
    : ['resume', 'finalize']

  return (
    <div className="relative flex flex-wrap items-center gap-2" role="group" aria-label="Session controls">
      {shown.map((a) => button(a, a === 'start' || a === 'resume'))}
      {confirmStop && (
        <Confirm
          title="Stop immediately?"
          body="The calls in progress are killed and their work is discarded. This is different from pausing, which lets the current step finish. You can resume or finalize afterwards."
          confirm="Stop now"
          danger
          onCancel={() => setConfirmStop(false)}
          onConfirm={() => { setConfirmStop(false); onAction('stop') }}
        />
      )}
      {confirmFinalize && (
        <Confirm
          title="Finalize this session?"
          body={isBusy(runState)
            ? 'The current step finishes, then the deliverable is written from what exists. Finalizing cannot be undone.'
            : 'The deliverable is written from what exists now. Finalizing cannot be undone.'}
          confirm="Finalize"
          onCancel={() => setConfirmFinalize(false)}
          onConfirm={() => { setConfirmFinalize(false); onAction('finalize') }}
        />
      )}
    </div>
  )
}

export function Confirm(props: { title: string; body: string; confirm: string; danger?: boolean; onCancel: () => void; onConfirm: () => void }) {
  return (
    <div role="alertdialog" aria-label={props.title} aria-describedby="confirm-body"
      className="absolute right-0 top-full z-30 mt-2 w-80 rounded-xl border border-line bg-surface p-4 shadow-xl">
      <p className="text-sm font-semibold">{props.title}</p>
      <p id="confirm-body" className="mt-1.5 text-sm text-muted">{props.body}</p>
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" onClick={props.onCancel}>Cancel</Button>
        <Button variant={props.danger ? 'danger' : 'primary'} onClick={props.onConfirm}>{props.confirm}</Button>
      </div>
    </div>
  )
}
