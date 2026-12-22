// Снимок состояния сервера (/api/overview) и производные данные; общий для всех экранов.
import { reactive, computed } from 'vue'
import { api, session, selectService } from './api.js'
import { hsState } from './i18n.js'
import { STATS_REFRESH_MS } from './limits.js'

export const snap = reactive({ data: null, at: 0, error: null, loading: false, stats: null, statsAt: 0 })

export async function refresh() {
  if (snap.loading) return
  if (!session.svc) { snap.data = null; return }          // ни одного сервиса: экран «Сервисы»
  snap.loading = true
  const svc = session.svc
  try {
    const d = await api('overview')
    if (svc !== session.svc) return                         // пока ждали, переключили сервис
    snap.data = d
    snap.at = Date.now()
    snap.error = null
  } catch (e) {
    if (svc === session.svc) snap.error = e
  } finally {
    snap.loading = false
  }
}

// трафик текущего месяца по клиентам (живой): для полос и KPI
export async function refreshStats(force) {
  if (!session.svc) return
  if (!force && snap.stats && Date.now() - snap.statsAt < STATS_REFRESH_MS) return
  const svc = session.svc
  try {
    const d = await api('stats')
    if (svc !== session.svc) return
    snap.stats = d
    snap.statsAt = Date.now()
  } catch { /* полосы просто не покажутся */ }
}

// переключение сервиса: прежний снимок не показываем ни секунды
export function switchService(id) {
  selectService(id)
  Object.assign(snap, { data: null, error: null, stats: null, statsAt: 0, loading: false })
  refresh(); refreshStats(true)
}

export const status = computed(() => snap.data?.status || null)
export const clients = computed(() => snap.data?.clients?.clients || [])
export const outbounds = computed(() => snap.data?.outbounds || [])
// Состояние outbound'а для показа. warn — пробы не отвечают, но туннель жив (свежее рукопожатие): чаще всего
// виноваты адреса проб или ICMP на выходе, а не сам выход. Балансер такой outbound всё равно не использует.
export const HS_FRESH = 180
export function obHealth(o, observer) {
  if (!o.up) return 'dead'
  if (!observer || o.alive == null) return 'unknown'
  if (o.alive) return 'alive'
  const now = snap.data?.now || Math.floor(Date.now() / 1000)
  return o.latest_handshake && now - o.latest_handshake < HS_FRESH ? 'warn' : 'dead'
}
export const balancer = computed(() => snap.data?.balancer || null)
export const cascade = computed(() => status.value?.cascade || null)
export const busy = computed(() => snap.data?.busy || null)

// маршрут клиента: пока CLI его не отдаёт — каскад по умолчанию
export function routeOf(c) {
  if (c.route) return c.route
  const on = cascade.value?.enabled
  return { mode: 'cascade', outbound: null, fallback: null, effective: { target: on ? 'cascade' : 'direct', outbound: null, reason: on ? 'configured' : 'cascade_off' }, legacy: true }
}
export const routeSupported = computed(() => !!session.cascade)     // маршруты есть у awg-manager (там, где каскад)
// какие маршруты можно выбрать сейчас: каскад — только если включён, outbound — только если есть
export const routeChoices = computed(() => ({ cascade: !!cascade.value?.enabled, direct: true, outbound: outbounds.value.length > 0 }))

export const monthUsage = computed(() => {
  const m = {}
  for (const c of snap.stats?.clients || []) if (!c.removed) m[c.name] = c
  return m
})

export const enriched = computed(() => clients.value.map((c) => ({
  ...c, hs: hsState(c.latest_handshake), route: routeOf(c), usage: monthUsage.value[c.name] || null,
  ip: (c.ips[0] || '').replace(/\/32$/, ''),
})))

export const onlineCount = computed(() => enriched.value.filter((c) => c.hs === 'online').length)

// через какого клиента админ сидит в панели (адрес из подсети VPN)
export const selfClient = computed(() => enriched.value.find((c) => c.ip && c.ip === session.clientIp)?.name || null)
export const viaVpn = computed(() => {
  const sub = status.value?.subnet
  if (!sub || !session.clientIp) return false
  const [net, bits] = sub.split('/')
  const toInt = (ip) => ip.split('.').reduce((a, b) => (a << 8) + (+b), 0) >>> 0
  const mask = bits === '0' ? 0 : (~0 << (32 - +bits)) >>> 0
  return ((toInt(session.clientIp) & mask) >>> 0) === ((toInt(net) & mask) >>> 0)
})

// пункты «Внимание»: проблема и где её исправить
export const attention = computed(() => {
  const s = status.value
  if (!s || !s.configured) return []
  const out = []
  if (s.service !== 'active') out.push({ level: 'bad', key: 'att.service', to: '/server' })
  if (s.ip_forward === false) out.push({ level: 'bad', key: 'att.forward', to: '/server/diagnostics' })
  if (s.ufw && s.ufw.active && !s.ufw.port_rule) out.push({ level: 'warn', key: 'att.ufwPort', to: '/server/diagnostics' })
  for (const b of s.firewall?.blockers || []) out.push({ level: 'warn', key: 'att.blocker', arg: b, to: '/server/diagnostics' })
  if (s.kmod && s.engine === 'kernel' && s.kmod.version && !s.kmod.built_for_kernel) out.push({ level: 'warn', key: 'att.kmod', to: '/server/engine' })
  if (s.kmod && s.kmod.foreign) out.push({ level: 'warn', key: 'att.foreign', to: '/server/engine' })
  const c = s.cascade
  if (c && c.enabled) {
    if (!c.rules_ok) out.push({ level: 'bad', key: 'att.rules', to: '/cascade' })
    if (!c.observer) out.push({ level: 'warn', key: 'att.observer', to: '/cascade' })
    if (c.outbounds_total && c.outbounds_alive === 0) out.push({ level: 'bad', key: 'att.allDead', to: '/cascade' })
  }
  return out
})
