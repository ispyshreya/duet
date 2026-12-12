import { useEffect, useRef, useState } from 'react'
import { ApiError, api, eventsUrl } from '../lib/api'
import type { SessionDetail } from '../lib/types'

export type Connection = 'connecting' | 'live' | 'reconnecting' | 'ended' | 'unauthorized' | 'missing'

const CLOSED = 2 // EventSource.CLOSED; the constant is not available to a test double
const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000]

export interface StreamOptions {
  /** Called when the stream's reconnection finds the sign-in gone. */
  onUnauthorized?: () => void
  backoff?: number[]
}

/**
 * Follows one session over Server-Sent Events. Every (re)connection begins with a full snapshot from the
 * backend, so reconnecting after a refresh, a sleep or a dropped connection can never leave stale or doubled
 * data. When the browser gives up on the stream (a closed EventSource), this reconnects itself with backoff.
 */
export function useSessionStream(id: string | null, options: StreamOptions = {}) {
  const [detail, setDetail] = useState<SessionDetail | null>(null)
  const [connection, setConnection] = useState<Connection>('connecting')
  const optionsRef = useRef(options)
  optionsRef.current = options

  useEffect(() => {
    setDetail(null)
    setConnection('connecting')
    if (!id) return
    let source: EventSource | null = null
    let timer: ReturnType<typeof setTimeout> | undefined
    let attempt = 0
    let stopped = false

    const connect = () => {
      if (stopped) return
      const es = new EventSource(eventsUrl(id))
      source = es
      const accept = (e: Event) => {
        if (stopped || source !== es) return
        attempt = 0
        setDetail(JSON.parse((e as MessageEvent).data) as SessionDetail)
        setConnection('live')
      }
      es.addEventListener('snapshot', accept)
      es.addEventListener('update', accept)
      es.addEventListener('end', () => {
        if (source !== es) return
        es.close()
        setConnection('ended')
      })
      es.onerror = () => {
        if (stopped || source !== es) return
        if (es.readyState !== CLOSED) {
          setConnection('reconnecting') // the browser is retrying by itself
          return
        }
        es.close()
        setConnection('reconnecting')
        void (async () => {
          try {
            // A plain request tells "signed out" and "no such session" apart from "backend unreachable".
            const latest = await api.session(id)
            if (stopped) return
            setDetail(latest)
          } catch (error) {
            if (stopped) return
            if (error instanceof ApiError && error.status === 401) {
              setConnection('unauthorized')
              optionsRef.current.onUnauthorized?.()
              return
            }
            if (error instanceof ApiError && error.status === 404) {
              setConnection('missing')
              return
            }
          }
          if (stopped) return
          const steps = optionsRef.current.backoff ?? BACKOFF_MS
          const wait = steps[Math.min(attempt, steps.length - 1)]
          attempt += 1
          timer = setTimeout(connect, wait)
        })()
      }
    }
    connect()
    return () => {
      stopped = true
      if (timer) clearTimeout(timer)
      source?.close()
    }
  }, [id])

  return { detail, connection }
}
