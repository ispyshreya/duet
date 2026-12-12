import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, loadSession, onUnauthorized, resetAuth } from '../lib/api'
import { installFetch } from './fakes'

beforeEach(() => resetAuth())
afterEach(() => { onUnauthorized(null); vi.unstubAllGlobals() })

describe('api client', () => {
  it('reads send no CSRF header; writes fetch the token once and send it', async () => {
    const calls = installFetch((m, p) =>
      p === '/api/auth/session' ? [200, { csrf_token: 'tok', max_active_sessions: 1 }]
      : m === 'GET' ? [200, { sessions: [] }] : [200, { ok: 1 }])
    await api.sessions()
    expect(calls.map((c) => c.path)).toEqual(['/api/sessions'])
    expect(calls[0].headers['X-CSRF-Token']).toBeUndefined()
    await api.act('20261211-101010-abcdef', 'start')
    await api.act('20261211-101010-abcdef', 'pause')
    const writes = calls.filter((c) => c.method === 'POST')
    expect(writes.map((c) => c.headers['X-CSRF-Token'])).toEqual(['tok', 'tok'])
    expect(calls.filter((c) => c.path === '/api/auth/session')).toHaveLength(1)
  })

  it('refreshes a rejected CSRF token once and retries', async () => {
    let tokens = 0
    let attempts = 0
    const calls = installFetch((_m, p) => {
      if (p === '/api/auth/session') return [200, { csrf_token: `tok${++tokens}`, max_active_sessions: 1 }]
      return ++attempts === 1 ? [403, { detail: 'bad CSRF token' }] : [200, { ok: true }]
    })
    await api.act('20261211-101010-abcdef', 'stop')
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.headers['X-CSRF-Token'])).toEqual(['tok1', 'tok2'])
  })

  it('signals sign-out on 401 without leaking the response', async () => {
    const handler = vi.fn()
    onUnauthorized(handler)
    installFetch(() => [401, { detail: 'sign in with the link the launcher printed' }])
    await expect(api.sessions()).rejects.toMatchObject({ status: 401, message: 'You are signed out.' })
    expect(handler).toHaveBeenCalledOnce()
  })

  it('a 401 while loading the session also fails cleanly', async () => {
    installFetch(() => [401, { detail: 'x' }])
    await expect(loadSession()).rejects.toBeInstanceOf(ApiError)
  })

  it('turns validation errors and coded conflicts into readable messages', async () => {
    installFetch((_m, p) => {
      if (p === '/api/auth/session') return [200, { csrf_token: 't', max_active_sessions: 1 }]
      if (p === '/api/sessions') return [422, { detail: [{ loc: ['body', 'agents', 0, 'model'], msg: 'bad model' }, { loc: ['body', 'topic'], msg: 'empty' }] }]
      return [409, { detail: 'the limit of 1 active session(s) is reached', code: 'too_many_active' }]
    })
    await expect(api.create({})).rejects.toMatchObject({ status: 422, message: 'agents › 0 › model: bad model; topic: empty' })
    await expect(api.act('20261211-101010-abcdef', 'start')).rejects.toMatchObject({ status: 409, code: 'too_many_active' })
  })
})
