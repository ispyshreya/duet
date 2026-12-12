import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import type { Message, Options, SessionSummary } from '../lib/types'

/** The history list: loaded once, refreshed on a timer and whenever the caller asks. */
export function useSessionList(intervalMs = 10000) {
  const [sessions, setSessions] = useState<SessionSummary[] | null>(null)
  const [failed, setFailed] = useState(false)
  const refresh = useCallback(async () => {
    try {
      setSessions(await api.sessions())
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])
  useEffect(() => {
    void refresh()
    const timer = setInterval(() => void refresh(), intervalMs)
    return () => clearInterval(timer)
  }, [refresh, intervalMs])
  return { sessions, failed, refresh }
}

export function useOptions() {
  const [options, setOptions] = useState<Options | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api.options().then((o) => live && setOptions(o)).catch((e: Error) => live && setError(e.message))
    return () => { live = false }
  }, [])
  return { options, error }
}

/** The conversation. Refetched when the number of calls or the lifecycle state changes; a slow response
 *  that arrives after a newer one is dropped. */
export function useMessages(id: string, calls: number | undefined, runState: string | undefined) {
  const [messages, setMessages] = useState<Message[]>([])
  const [loaded, setLoaded] = useState(false)
  const ticket = useRef(0)
  useEffect(() => {
    setMessages([])
    setLoaded(false)
  }, [id])
  useEffect(() => {
    if (calls === undefined) return
    const mine = ++ticket.current
    api.messages(id).then((r) => {
      if (ticket.current === mine) {
        setMessages(r.messages)
        setLoaded(true)
      }
    }).catch(() => undefined)
  }, [id, calls, runState])
  return { messages, loaded }
}
