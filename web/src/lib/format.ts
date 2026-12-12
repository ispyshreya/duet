export function shorten(text: string, limit: number): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length <= limit ? flat : `${flat.slice(0, limit - 1).trimEnd()}…`
}

export function relativeTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso)
  if (Number.isNaN(then.getTime())) return ''
  const seconds = Math.round((now.getTime() - then.getTime()) / 1000)
  if (seconds < 45) return 'just now'
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`
  if (seconds < 86400 * 7) return `${Math.round(seconds / 86400)} d ago`
  return then.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

export function fullTime(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString()
}

export const num = (n: number | null | undefined): string => (n === null || n === undefined ? 'n/a' : n.toLocaleString())

export function seconds(s: number): string {
  if (s < 90) return `${s.toFixed(1)} s`
  return `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`
}

export const STEP_LABEL: Record<string, string> = {
  propose: 'Proposal', critique: 'Critique', review: 'Review', revise: 'Revision', synthesis: 'Summary',
}
export const STEP_ROUND_TITLE: Record<string, string> = {
  propose: 'Proposals', critique: 'Critique', review: 'Review', revise: 'Revision', synthesis: 'Summary',
}
export const stepLabel = (step: string) => STEP_LABEL[step] ?? step

/** One readable line from markdown: fences, emphasis marks and code ticks removed. For headings and previews. */
export function snippet(text: string, limit: number): string {
  const plain = text
    .replace(/```[a-zA-Z0-9_-]*\n?/g, ' ')
    .replace(/[`*_#>]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  return plain.length <= limit ? plain : `${plain.slice(0, limit - 1).trimEnd()}…`
}
