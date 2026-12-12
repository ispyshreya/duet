import type { Action, RunState } from './types'

export interface ActionState { enabled: boolean; why?: string }

export const ACTION_LABEL: Record<Action, string> = {
  start: 'Start discussion',
  pause: 'Pause after this step',
  resume: 'Resume',
  stop: 'Stop now',
  finalize: 'Finalize',
}

export const ACTION_HELP: Record<Action, string> = {
  start: 'Begin the discussion with the configured agents.',
  pause: 'Let the calls in progress finish, then wait. Nothing is lost and you can resume.',
  resume: 'Continue from the saved state. A failed call is retried.',
  stop: 'Kill the running calls immediately. Work in progress is discarded; you can resume or finalize.',
  finalize: 'Wrap up from what exists now and write the deliverable. This cannot be undone.',
}

const RESTING: RunState[] = ['paused', 'stopped', 'interrupted', 'error']

/** Which controls make sense in each lifecycle state. The backend enforces the same rules; this only
 *  keeps the interface from offering what would be refused. */
export function actionStates(runState: RunState, controllable: boolean): Record<Action, ActionState> {
  const no = (why: string): ActionState => ({ enabled: false, why })
  const none = (why: string) => ({ start: no(why), pause: no(why), resume: no(why), stop: no(why), finalize: no(why) })
  if (!controllable) return none('This session was made with the command line and is read-only here.')
  if (runState === 'finalized') return none('The session is finalized.')
  const yes: ActionState = { enabled: true }
  return {
    start: runState === 'not_started' ? yes : no('The discussion has already started.'),
    pause:
      runState === 'running' ? yes
      : runState === 'pausing' ? no('Already pausing after the current step.')
      : no('Nothing is running.'),
    resume: RESTING.includes(runState) ? yes : no(runState === 'not_started' ? 'Start it first.' : 'It is already running.'),
    stop:
      runState === 'running' || runState === 'pausing' ? yes
      : runState === 'finalizing' ? no('Finalizing is almost done.')
      : no('Nothing is running.'),
    finalize:
      runState === 'finalizing' ? no('Already finalizing.')
      : runState === 'not_started' || runState === 'running' || runState === 'pausing' || RESTING.includes(runState) ? yes
      : no('Not available.'),
  }
}

export const STATE_LABEL: Record<RunState, string> = {
  not_started: 'Ready',
  running: 'Running',
  pausing: 'Pausing…',
  finalizing: 'Finalizing…',
  paused: 'Paused',
  stopped: 'Stopped',
  interrupted: 'Interrupted',
  error: 'Needs attention',
  finalized: 'Finalized',
}

export type Tone = 'neutral' | 'live' | 'warn' | 'bad' | 'done'
export const STATE_TONE: Record<RunState, Tone> = {
  not_started: 'neutral', running: 'live', pausing: 'warn', finalizing: 'live', paused: 'warn',
  stopped: 'bad', interrupted: 'warn', error: 'bad', finalized: 'done',
}

export const isBusy = (s: RunState) => s === 'running' || s === 'pausing' || s === 'finalizing'

/** A plain-language gloss on the engine's stop reason; the reason itself is always shown too. */
export function reasonGloss(reason: string | null): string {
  if (!reason) return ''
  if (reason === 'completed') return 'The planning flow ended: no further rounds were needed or the round limit was reached. Any unresolved disagreements are listed.'
  if (reason.startsWith('early stop')) return 'Stopped early because no agent had a new objection. Disagreements were not turned into agreement.'
  if (reason === 'finalized by user') return 'You finalized the session before the flow ended on its own.'
  if (reason.startsWith('budget')) return 'A budget limit was reached, so the session was finalized from what existed.'
  if (reason.startsWith('usage limit')) return 'A provider reported its usage limit, so the session was finalized from what existed.'
  return ''
}
