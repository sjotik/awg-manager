// Panel API requests. The server sets the session cookie; changing requests carry the CSRF token header.
import { reactive } from 'vue'
import { prefs } from './i18n.js'
import { limits, API_TIMEOUT_MS, JOB_MAX_MS, JOB_POLL_FIRST_MS, JOB_POLL_MAX_MS, JOB_POLL_TIMEOUT_MS, JOB_START_TIMEOUT_MS } from './limits.js'

// The panel (awg-manager-panel) manages the installed services: svc is the selected one (awg | wg, kept in
// the browser), package/cascade/engine are its properties; services lists all with their state.
export const session = reactive({ ready: false, authed: false, csrf: null, panel: '', package: '', cascade: false, engine: false,
  clientIp: '', services: [], svc: localStorage.getItem('svc') || '' })

export const configured = () => session.services.filter((x) => x.configured)

// select a service into session; default: the first configured (or first installed) one
export function selectService(id) {
  const list = session.services
  const s = list.find((x) => x.id === id && x.installed) || list.find((x) => x.configured) || list.find((x) => x.installed) || null
  session.svc = s ? s.id : ''
  if (s) localStorage.setItem('svc', s.id)
  Object.assign(session, { package: s ? s.package : 'awg-manager', cascade: !!s?.cascade, engine: !!s?.engine })
  if (session.authed) document.title = s ? `${s.package} · ${session.panel}` : session.panel
}

export class ApiError extends Error {
  constructor(status, data) {
    super((data && (data.message || data.error)) || `HTTP ${status}`)
    this.status = status
    this.data = data || {}
    this.key = this.data.error
  }
}

function url(path, params = {}) {
  const q = new URLSearchParams({ lang: prefs.lang })
  for (const [k, v] of Object.entries(params)) if (v != null && v !== '') q.set(k, v)
  return `api/${path}?${q}`
}
// file links (QR, config, archive) are opened by the browser without headers, so the service goes in the URL
export const fileUrl = (path, params) => url(path, { ...(session.svc ? { svc: session.svc } : {}), ...params })

export async function api(path, { method = 'GET', body, params, raw, timeout = API_TIMEOUT_MS } = {}) {
  const headers = {}
  if (session.svc) headers['X-Service'] = session.svc
  if (method !== 'GET') headers['X-CSRF-Token'] = session.csrf || ''
  if (body !== undefined && !raw) headers['Content-Type'] = 'application/json'
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), timeout)
  let r
  try {
    r = await fetch(url(path, params), {
      method, headers, credentials: 'same-origin', signal: ctl.signal,
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    })
  } catch (e) {
    throw new ApiError(0, { error: 'network', message: e.name === 'AbortError' ? 'timeout' : 'network error' })
  } finally {
    clearTimeout(timer)
  }
  const data = (r.headers.get('content-type') || '').includes('json') ? await r.json() : await r.text()
  if (r.status === 401 && path !== 'login') {
    session.authed = false
  }
  if (!r.ok) throw new ApiError(r.status, data)
  return data
}

export async function loadSession() {
  const s = await api('session')
  Object.assign(session, {
    ready: true, authed: s.authenticated, csrf: s.csrf || null, panel: s.package || '', setup: !!s.setup,
    clientIp: s.client_ip || '', user: s.user || '', mode: s.mode || '', services: s.services || [], version: s.version || '',
  })
  if (s.limits) Object.assign(limits, s.limits)
  selectService(session.svc)
  if (!document.querySelector('link[rel=icon]')) {
    const l = document.createElement('link'); l.rel = 'icon'; l.type = 'image/png'; l.href = './favicon.png'; document.head.appendChild(l)
  }
}

export async function login(user, password) {
  await api('login', { method: 'POST', body: { user, password } })
  await loadSession()
}

export async function logout() {
  try { await api('logout', { method: 'POST' }) } finally { session.authed = false; session.csrf = null }
}

// long operation: a server job, wait for its result; network errors (VPN restarting) are not failures
export async function runJob(op, { params = {}, body } = {}, onTick) {
  const { id } = await api('jobs', { method: 'POST', params: { op, ...params }, body, raw: body !== undefined, timeout: JOB_START_TIMEOUT_MS })
  const started = Date.now()
  let delay = JOB_POLL_FIRST_MS
  while (Date.now() - started < JOB_MAX_MS) {
    await new Promise((res) => setTimeout(res, delay))
    try {
      const j = await api(`jobs/${id}`, { timeout: JOB_POLL_TIMEOUT_MS })
      onTick && onTick(false)
      if (j.state === 'done') return j.result
      if (j.state === 'failed') throw new ApiError(400, j.error)
    } catch (e) {
      if (e.status && e.status !== 0 && e.status !== 503) throw e
      onTick && onTick(true)
      delay = Math.min(delay * 2, JOB_POLL_MAX_MS)
    }
  }
  throw new ApiError(0, { error: 'timeout', message: 'timeout' })
}
