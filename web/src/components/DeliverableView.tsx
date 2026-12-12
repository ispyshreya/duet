import { useEffect, useState } from 'react'
import { api, downloadUrl } from '../lib/api'
import { reasonGloss } from '../lib/actions'
import type { SessionDetail } from '../lib/types'
import { Markdown } from './Markdown'
import { Button, Icon, PATHS } from './ui'

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand?.('copy') ?? false
    area.remove()
    return ok
  }
}

export function DeliverableView({ detail }: { detail: SessionDetail }) {
  const [markdown, setMarkdown] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState<'yes' | 'no' | null>(null)
  useEffect(() => {
    let live = true
    setMarkdown(null)
    setError(null)
    api.deliverable(detail.id).then((r) => live && setMarkdown(r.markdown)).catch((e: Error) => live && setError(e.message))
    return () => { live = false }
  }, [detail.id, detail.has_deliverable])

  const early = detail.stop_reason !== null && detail.stop_reason !== 'completed'
  return (
    <div className="mx-auto w-full max-w-3xl px-5 py-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Final deliverable</h2>
        <div className="flex gap-2">
          <Button
            disabled={markdown === null}
            onClick={async () => {
              setCopied((await copyText(markdown ?? '')) ? 'yes' : 'no')
              setTimeout(() => setCopied(null), 2500)
            }}
          >
            <Icon d={PATHS.copy} />{copied === 'yes' ? 'Copied' : copied === 'no' ? 'Copy failed' : 'Copy Markdown'}
          </Button>
          <a href={downloadUrl(detail.id)} download className="inline-flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-1.5 text-sm font-medium hover:bg-panel">
            <Icon d={PATHS.download} />Download .md
          </a>
        </div>
      </div>
      <div className="mb-4 rounded-xl border border-line bg-panel/60 px-4 py-3 text-sm text-muted">
        <b className="text-ink">Reading this honestly:</b> the planners agree with each other; that is not confirmation from you.
        {detail.unresolved > 0 && <> {detail.unresolved} point(s) remain unresolved and are listed in the deliverable.</>}
        {early && <> This was finalized early ({detail.stop_reason}). {reasonGloss(detail.stop_reason)}</>}
      </div>
      <article className="rounded-2xl border border-line bg-surface px-6 py-5">
        {error ? <p className="text-sm text-bad" role="alert">{error}</p> : markdown === null ? <p className="text-sm text-muted">Loading…</p> : <Markdown>{markdown}</Markdown>}
      </article>
    </div>
  )
}
