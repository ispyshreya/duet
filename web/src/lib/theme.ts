import { useCallback, useEffect, useState } from 'react'

export type ThemeChoice = 'light' | 'dark' | 'system'
const KEY = 'duet.theme'

function read(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY)
    return v === 'light' || v === 'dark' ? v : 'system'
  } catch {
    return 'system'
  }
}

export function applyTheme(choice: ThemeChoice): boolean {
  const dark = choice === 'dark' || (choice === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  document.documentElement.classList.toggle('dark', !!dark)
  return !!dark
}

export function useTheme() {
  const [choice, setChoice] = useState<ThemeChoice>(read)
  const [dark, setDark] = useState(() => applyTheme(read()))
  useEffect(() => {
    setDark(applyTheme(choice))
    if (choice !== 'system') return
    const query = window.matchMedia?.('(prefers-color-scheme: dark)')
    const on = () => setDark(applyTheme('system'))
    query?.addEventListener?.('change', on)
    return () => query?.removeEventListener?.('change', on)
  }, [choice])
  const toggle = useCallback(() => {
    const next: ThemeChoice = dark ? 'light' : 'dark'
    try { localStorage.setItem(KEY, next) } catch { /* a private window may refuse; the theme still applies */ }
    setChoice(next)
  }, [dark])
  return { dark, toggle }
}
