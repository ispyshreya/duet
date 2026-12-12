import type {
  Action, ConsentStatus, Message, Options, ProviderStatus, SessionDetail, SessionSummary,
} from './types'

/** An error from the backend. `message` is safe to show: it is the backend's own short explanation. */
export class ApiError extends Error {
  status: number
  code?: string
  body: Record<string, unknown>
  constructor(status: number, message: string, body: Record<string, unknown> = {}) {
    super(message)
    this.status = status
    this.code = typeof body.code === 'string' ? body.code : undefined
    this.body = body
  }
}

// The CSRF token lives in memory only. The session cookie is HttpOnly, so scripts never see it either.
let csrf: string | null = null
let unauthorizedHandler: (() => void) | null = null

export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler
}

export function resetAuth(): void {
  csrf = null
}

function describe(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        const where = Array.isArray(d.loc) ? d.loc.filter((p: unknown) => p !== 'body').join(' › ') : ''
        return where ? `${where}: ${d.msg}` : String(d.msg)
      })
      .join('; ')
  }
  return `Request failed (${status})`
}

async function send(path: string, method: string, body?: unknown, retried = false): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'GET') {
    if (csrf === null) await loadSession()
    headers['X-CSRF-Token'] = csrf ?? ''
    if (body !== undefined) headers['Content-Type'] = 'application/json'
  }
  const response = await fetch(path, {
    method,
    headers,
    credentials: 'same-origin',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (response.status === 403 && method !== 'GET' && !retried) {
    const text = await response.clone().text()
    if (text.includes('CSRF')) {
      csrf = null
      return send(path, method, body, true)
    }
  }
  return response
}

async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await send(path, method, body)
  const text = await response.text()
  let parsed: unknown = null
  try {
    parsed = text ? JSON.parse(text) : null
  } catch {
    parsed = null
  }
  if (response.status === 401) {
    csrf = null
    unauthorizedHandler?.()
    throw new ApiError(401, 'You are signed out.')
  }
  if (!response.ok) {
    throw new ApiError(response.status, describe(parsed, response.status), (parsed as Record<string, unknown>) ?? {})
  }
  return parsed as T
}

export async function loadSession(): Promise<{ csrf_token: string; max_active_sessions: number }> {
  const response = await fetch('/api/auth/session', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
  if (response.status === 401) {
    csrf = null
    throw new ApiError(401, 'You are signed out.')
  }
  if (!response.ok) throw new ApiError(response.status, `Request failed (${response.status})`)
  const data = await response.json()
  csrf = data.csrf_token
  return data
}

export const api = {
  options: () => request<Options>('/api/options'),
  providerStatus: (name: string) => request<ProviderStatus>(`/api/providers/${name}/status`),
  sessions: () => request<{ sessions: SessionSummary[] }>('/api/sessions').then((r) => r.sessions),
  session: (id: string) => request<SessionDetail>(`/api/sessions/${id}`),
  messages: (id: string) => request<{ messages: Message[]; count: number }>(`/api/sessions/${id}/messages`),
  deliverable: (id: string) => request<{ markdown: string }>(`/api/sessions/${id}/deliverable`),
  create: (body: unknown) => request<SessionSummary & { consent_required: boolean }>('/api/sessions', 'POST', body),
  act: (id: string, action: Action) => request<SessionSummary>(`/api/sessions/${id}/${action}`, 'POST'),
  consent: (id: string) => request<ConsentStatus>(`/api/sessions/${id}/consent`),
  giveConsent: (id: string) => request<ConsentStatus>(`/api/sessions/${id}/consent`, 'POST', { acknowledged: true }),
  logout: () => request<{ signed_in: boolean }>('/api/auth/logout', 'POST'),
}

export const downloadUrl = (id: string) => `/api/sessions/${id}/deliverable.md?download=true`
export const eventsUrl = (id: string) => `/api/sessions/${id}/events`
