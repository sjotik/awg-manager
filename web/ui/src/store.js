// Server state snapshot (/api/overview) and derived data, shared by all views.
import { reactive, computed } from 'vue'
import { api, session, selectService } from './api.js'
import { hsState } from './i18n.js'
import { limits, STATS_REFRESH_MS } from './limits.js'

export const snap = reactive({ data: null, at: 0, error: null, loading: false, stats: null, statsAt: 0 })

export async function refresh() {
  if (snap.loading) return
  if (!session.svc) { snap.data = null; return }          // no service: the Services screen
  snap.loading = true
  const svc = session.svc
  try {
    const d = await api('overview')
    if (svc !== session.svc) return                         // the service was switched meanwhile
    snap.data = d
    snap.at = Date.now()
    snap.error = null
  } catch (e) {
    if (svc === session.svc) snap.error = e
  } finally {
    snap.loading = false
  }
}

// live current-month traffic totals for the Overview KPI
export async function refreshStats(force) {
  if (!session.svc) return
  if (!force && snap.stats && Date.now() - snap.statsAt < STATS_REFRESH_MS) return
  const svc = session.svc
  try {
    const d = await api('stats')
    if (svc !== session.svc) return
    snap.stats = d
    snap.statsAt = Date.now()
  } catch { /* bars are simply not shown */ }
}

// on service switch never show the previous snapshot
export function switchService(id) {
  selectService(id)
  Object.assign(snap, { data: null, error: null, stats: null, statsAt: 0, loading: false })
  refresh(); refreshStats(true)
}

export const status = computed(() => snap.data?.status || null)
export const clients = computed(() => snap.data?.clients?.clients || [])
export const outbounds = computed(() => snap.data?.outbounds || [])
// Outbound state for display. warn: probes fail but the tunnel is alive (fresh handshake); usually probe
// targets or ICMP on the exit are to blame, not the exit. The balancer skips such an outbound anyway.
export function obHealth(o, observer) {
  if (!o.up) return 'dead'
  if (!observer || o.alive == null) return 'unknown'
  if (o.alive) return 'alive'
  const now = snap.data?.now || Math.floor(Date.now() / 1000)
  return o.latest_handshake && now - o.latest_handshake < limits.online_seconds ? 'warn' : 'dead'
}
export const balancer = computed(() => snap.data?.balancer || null)
export const cascade = computed(() => status.value?.cascade || null)
export const busy = computed(() => snap.data?.busy || null)

// client route; cascade when the CLI does not report one
export function routeOf(c) {
  if (c.route) return c.route
  const on = cascade.value?.enabled
  return { mode: 'cascade', outbound: null, fallback: null, effective: { target: on ? 'cascade' : 'direct', outbound: null, reason: on ? 'configured' : 'cascade_off' }, legacy: true }
}
export const routeSupported = computed(() => !!session.cascade)     // routes exist in awg-manager (where the cascade is)
// routes selectable now: cascade only when enabled, outbound only when one exists
export const routeChoices = computed(() => ({ cascade: !!cascade.value?.enabled, direct: true, outbound: outbounds.value.length > 0 }))

export const enriched = computed(() => clients.value.map((c) => ({
  ...c, hs: hsState(c.latest_handshake), route: routeOf(c),
  ip: (c.ips[0] || '').replace(/\/32$/, ''),
})))

export const onlineCount = computed(() => enriched.value.filter((c) => c.hs === 'online').length)

// the client the admin uses to reach the panel (address in the VPN subnet)
export const selfClient = computed(() => enriched.value.find((c) => c.ip && c.ip === session.clientIp)?.name || null)
export const viaVpn = computed(() => {
  const sub = status.value?.subnet
  if (!sub || !session.clientIp) return false
  const [net, bits] = sub.split('/')
  const toInt = (ip) => ip.split('.').reduce((a, b) => (a << 8) + (+b), 0) >>> 0
  const mask = bits === '0' ? 0 : (~0 << (32 - +bits)) >>> 0
  return ((toInt(session.clientIp) & mask) >>> 0) === ((toInt(net) & mask) >>> 0)
})

// Attention items: the problem and where to fix it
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
