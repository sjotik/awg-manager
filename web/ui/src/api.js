// Запросы к API панели. Cookie сессии ставит сервер; токен CSRF — в заголовке изменяющих запросов.
import { reactive } from 'vue'
import { prefs } from './i18n.js'
import { limits, JOB_MAX_MS } from './limits.js'

// Панель — отдельный пакет (awg-manager-panel) и управляет установленными сервисами: svc — выбранный
// (awg | wg, хранится в браузере), package/cascade/engine — его свойства; services — все с их состоянием.
export const session = reactive({ ready: false, authed: false, csrf: null, panel: '', package: '', cascade: false, engine: false,
  clientIp: '', services: [], svc: localStorage.getItem('svc') || '' })

export const configured = () => session.services.filter((x) => x.configured)

// выбрать сервис: свойства — в session; без выбора — первый настроенный (или первый установленный)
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
// ссылки на файлы (QR, конфиг, архив) открывает браузер сам, без заголовков — сервис передаётся в адресе
export const fileUrl = (path, params) => url(path, { ...(session.svc ? { svc: session.svc } : {}), ...params })

export async function api(path, { method = 'GET', body, params, raw, timeout = 40000 } = {}) {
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

// долгая операция: задание на сервере, ждём его итога; сетевые ошибки (VPN перезапускается) — не сбой
export async function runJob(op, { params = {}, body } = {}, onTick) {
  const { id } = await api('jobs', { method: 'POST', params: { op, ...params }, body, raw: body !== undefined, timeout: 120000 })
  const started = Date.now()
  let delay = 1000
  while (Date.now() - started < JOB_MAX_MS) {
    await new Promise((res) => setTimeout(res, delay))
    try {
      const j = await api(`jobs/${id}`, { timeout: 8000 })
      onTick && onTick(false)
      if (j.state === 'done') return j.result
      if (j.state === 'failed') throw new ApiError(400, j.error)
    } catch (e) {
      if (e.status && e.status !== 0 && e.status !== 503) throw e
      onTick && onTick(true)
      delay = Math.min(delay * 2, 10000)
    }
  }
  throw new ApiError(0, { error: 'timeout', message: 'timeout' })
}
