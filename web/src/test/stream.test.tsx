import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useSessionStream } from '../hooks/useSessionStream'
import { onUnauthorized, resetAuth } from '../lib/api'
import { FakeEventSource, ID, detail, installEventSource, installFetch } from './fakes'

beforeEach(() => { installEventSource(); resetAuth() })
afterEach(() => { vi.unstubAllGlobals(); onUnauthorized(null) })

const fast = { backoff: [5] }

describe('the live stream', () => {
  it('shows nothing until the backend sends a snapshot, then follows updates', () => {
    installFetch(() => undefined)
    const { result } = renderHook(() => useSessionStream(ID, fast))
    expect(result.current).toMatchObject({ detail: null, connection: 'connecting' })
    expect(FakeEventSource.last.url).toBe(`/api/sessions/${ID}/events`)
    act(() => FakeEventSource.last.emit('snapshot', detail({ calls: 1 })))
    expect(result.current.connection).toBe('live')
    expect(result.current.detail?.calls).toBe(1)
    act(() => FakeEventSource.last.emit('update', detail({ calls: 2, run_state: 'running' })))
    expect(result.current.detail).toMatchObject({ calls: 2, run_state: 'running' })
  })

  it('reports a browser-managed retry as reconnecting and recovers on the next snapshot', () => {
    installFetch(() => undefined)
    const { result } = renderHook(() => useSessionStream(ID, fast))
    act(() => FakeEventSource.last.emit('snapshot', detail({ calls: 1 })))
    act(() => FakeEventSource.last.fail(false))
    expect(result.current.connection).toBe('reconnecting')
    expect(result.current.detail?.calls).toBe(1) // the last known state stays on screen
    act(() => FakeEventSource.last.emit('update', detail({ calls: 3 })))
    expect(result.current).toMatchObject({ connection: 'live' })
    expect(result.current.detail?.calls).toBe(3)
  })

  it('opens a fresh connection itself when the browser gives up, and replaces state from its snapshot', async () => {
    installFetch((_m, p) => (p === `/api/sessions/${ID}` ? [200, detail({ calls: 2 })] : undefined))
    const { result } = renderHook(() => useSessionStream(ID, fast))
    act(() => FakeEventSource.last.emit('snapshot', detail({ calls: 1 })))
    const first = FakeEventSource.last
    act(() => first.fail(true))
    expect(first.closed).toBe(true)
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(2))
    expect(result.current.connection).toBe('reconnecting')
    act(() => FakeEventSource.last.emit('snapshot', detail({ calls: 5, run_state: 'paused' })))
    expect(result.current.connection).toBe('live')
    expect(result.current.detail).toMatchObject({ calls: 5, run_state: 'paused' })
  })

  it('keeps retrying with backoff while the backend is unreachable', async () => {
    installFetch(() => { throw new TypeError('network down') })
    const { result } = renderHook(() => useSessionStream(ID, fast))
    // the probe request itself fails (network), which is not a 401/404, so the hook retries
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('network down') }))
    act(() => FakeEventSource.last.fail(true))
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThanOrEqual(2))
    act(() => FakeEventSource.last.fail(true))
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThanOrEqual(3))
    expect(result.current.connection).toBe('reconnecting')
  })

  it('stops and reports unauthorized when the sign-in has gone, and tells the app', async () => {
    const handler = vi.fn()
    onUnauthorized(handler)
    installFetch(() => [401, { detail: 'x' }])
    const { result } = renderHook(() => useSessionStream(ID, { ...fast, onUnauthorized: handler }))
    act(() => FakeEventSource.last.fail(true))
    await waitFor(() => expect(result.current.connection).toBe('unauthorized'))
    expect(handler).toHaveBeenCalled()
    await new Promise((r) => setTimeout(r, 30))
    expect(FakeEventSource.instances).toHaveLength(1) // no reconnect storm
  })

  it('reports a session that does not exist and stops', async () => {
    installFetch(() => [404, { detail: 'not found' }])
    const { result } = renderHook(() => useSessionStream(ID, fast))
    act(() => FakeEventSource.last.fail(true))
    await waitFor(() => expect(result.current.connection).toBe('missing'))
    expect(FakeEventSource.instances).toHaveLength(1)
  })

  it('closes for good when the backend says the session ended', () => {
    installFetch(() => undefined)
    const { result } = renderHook(() => useSessionStream(ID, fast))
    act(() => FakeEventSource.last.emit('snapshot', detail({ run_state: 'finalized', status: 'finalized' })))
    act(() => FakeEventSource.last.emit('end'))
    expect(result.current.connection).toBe('ended')
    expect(FakeEventSource.last.closed).toBe(true)
  })

  it('closes the stream on unmount and on switching sessions, ignoring late events from the old one', () => {
    installFetch(() => undefined)
    const { result, rerender, unmount } = renderHook(({ id }) => useSessionStream(id, fast), { initialProps: { id: ID } })
    const old = FakeEventSource.last
    rerender({ id: '20261211-111111-bcdef0' })
    expect(old.closed).toBe(true)
    expect(FakeEventSource.last.url).toContain('20261211-111111-bcdef0')
    act(() => old.emit('update', detail({ calls: 99 })))
    expect(result.current.detail).toBeNull()
    unmount()
    expect(FakeEventSource.last.closed).toBe(true)
  })
})
