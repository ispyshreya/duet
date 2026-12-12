import { useState } from 'react'
import { Button } from './ui'

/** Codex's Windows sandbox changes filesystem permissions. Nothing runs until the person says so here;
 *  the backend refuses to start Codex without this recorded consent. */
export function ConsentDialog(props: { warning: string; repo: string | null; busy: boolean; error: string | null; onCancel: () => void; onAllow: () => void }) {
  const [understood, setUnderstood] = useState(false)
  return (
    <div className="fixed inset-0 z-40 grid place-items-center bg-black/40 p-4" role="presentation">
      <div role="dialog" aria-modal="true" aria-labelledby="consent-title" className="w-full max-w-lg rounded-2xl border border-line bg-surface p-6 shadow-2xl">
        <h2 id="consent-title" className="text-lg font-semibold">Allow Codex to change file permissions?</h2>
        <p className="mt-3 text-sm leading-relaxed">{props.warning}</p>
        <p className="mt-3 text-sm text-muted">
          {props.repo ? <>This applies to the repository <code className="font-mono">{props.repo}</code>.</> : 'This session uses no repository.'}{' '}
          Your choice is remembered for that repository. Running the agents in a separate Windows account or a virtual machine keeps your personal profile out of reach.
        </p>
        <label className="mt-4 flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" checked={understood} onChange={(e) => setUnderstood(e.target.checked)} />
          <span>I understand these permission changes persist after duet exits and are not removed by duet.</span>
        </label>
        {props.error && <p role="alert" className="mt-3 text-sm text-bad">{props.error}</p>}
        <div className="mt-5 flex justify-end gap-2">
          <Button variant="ghost" onClick={props.onCancel}>Not now</Button>
          <Button variant="primary" disabled={!understood || props.busy} onClick={props.onAllow}>Allow and continue</Button>
        </div>
      </div>
    </div>
  )
}
