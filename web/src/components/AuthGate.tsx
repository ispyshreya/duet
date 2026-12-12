import { Button } from './ui'

/** Shown when there is no valid sign-in. It says what to do and nothing about the backend's internals. */
export function SignedOut({ expired, onRetry }: { expired: boolean; onRetry: () => void }) {
  return (
    <main className="grid min-h-full place-items-center p-6">
      <div className="w-full max-w-md rounded-2xl border border-line bg-surface p-7 text-center shadow-sm">
        <div className="mx-auto mb-4 grid h-11 w-11 place-items-center rounded-xl bg-accent text-white dark:text-[#101114]" aria-hidden>
          <svg viewBox="0 0 32 32" className="h-7 w-7"><circle cx="12" cy="16" r="5" fill="currentColor" /><circle cx="20" cy="16" r="5" fill="currentColor" fillOpacity=".55" /></svg>
        </div>
        <h1 className="text-xl font-semibold tracking-tight">{expired ? 'Your session has ended' : 'Sign in to duet'}</h1>
        <p className="mt-2 text-sm text-muted">
          duet runs on your own computer and signs you in with a one-time link. Open the link that the launcher shows when it starts
          (it opens in your browser automatically). Each link works once, so restart the launcher for a new one if this one was used.
        </p>
        <Button variant="primary" className="mt-5" onClick={onRetry}>I have signed in — check again</Button>
      </div>
    </main>
  )
}

export function Unreachable({ onRetry }: { onRetry: () => void }) {
  return (
    <main className="grid min-h-full place-items-center p-6">
      <div className="w-full max-w-md rounded-2xl border border-line bg-surface p-7 text-center">
        <h1 className="text-lg font-semibold">Can't reach the duet backend</h1>
        <p className="mt-2 text-sm text-muted">Make sure it is still running in its terminal window, then try again.</p>
        <Button variant="primary" className="mt-5" onClick={onRetry}>Try again</Button>
      </div>
    </main>
  )
}
