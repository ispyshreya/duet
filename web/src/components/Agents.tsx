import type { AgentInfo } from '../lib/types'
import { cx } from './ui'

/** Identity follows the agent's position (first or second), not its provider, so two agents of the same
 *  provider stay distinguishable. The name is always written out, never colour alone. */
export const slotOf = (agents: AgentInfo[], name: string): 0 | 1 => (agents.findIndex((a) => a.name === name) === 1 ? 1 : 0)

export const SLOT = [
  { text: 'text-a', soft: 'bg-a-soft', ring: 'border-a/35', solid: 'bg-a' },
  { text: 'text-b', soft: 'bg-b-soft', ring: 'border-b/35', solid: 'bg-b' },
] as const

/** Two characters, so "claude" and "codex" differ and "claude_2" reads as C2. */
export function initials(name: string): string {
  const parts = name.split('_').filter(Boolean)
  if (parts.length > 1) return (parts[0][0] + parts[1][0]).toUpperCase()
  return (name.slice(0, 1).toUpperCase() + name.slice(1, 2).toLowerCase()) || '?'
}

export function Avatar({ name, slot, size = 'md' }: { name: string; slot: 0 | 1; size?: 'sm' | 'md' }) {
  return (
    <span
      aria-hidden
      className={cx(
        'grid shrink-0 place-items-center rounded-xl font-semibold',
        SLOT[slot].soft, SLOT[slot].text,
        size === 'md' ? 'h-8 w-8 text-sm' : 'h-6 w-6 text-xs',
      )}
    >
      {initials(name)}
    </span>
  )
}

export function agentBadge(a: AgentInfo | undefined): string {
  if (!a) return ''
  return [a.provider, a.model, a.effort ? `effort ${a.effort}` : null, a.role !== 'peer' ? a.role : null].filter(Boolean).join(' · ')
}
