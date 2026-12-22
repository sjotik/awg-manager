<script setup>
// Схема: клиенты → сервер → [балансер → outbound'ы → интернет] и [→ интернет напрямую].
// Раскладка детерминированная по колонкам; на узкой ширине — вертикальный поток из карточек.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { t, ago, bytes, prefs } from '../i18n.js'
import { countryName } from './Flag.vue'
import { ICONS } from '../icons.js'
const GLOBE = ICONS.globe
import { session } from '../api.js'
import { go } from '../router.js'
import { status, enriched, outbounds, balancer, cascade, obHealth } from '../store.js'

const props = defineProps({ compact: Boolean, onlineOnly: Boolean, maxClients: { type: Number, default: 12 } })

const wrap = ref(null)
const width = ref(1000)
let ro = null
onMounted(() => {
  ro = new ResizeObserver(([e]) => { width.value = e.contentRect.width })
  ro.observe(wrap.value)
})
onUnmounted(() => ro && ro.disconnect())
const narrow = computed(() => width.value < 600)

const hover = ref(null)        // { ids:Set, tip:{title, lines}, x, y }

const COL = { client: 120, server: 350, bal: 550, ob: 720, net: 975 }
const W = 1060

function initials(n) { return n.replace(/[^A-Za-z0-9]/g, '').slice(0, 2).toUpperCase() || '?' }
function curve(a, b) {
  const mx = (a.x + b.x) / 2
  return `M${a.x} ${a.y} C${mx} ${a.y}, ${mx} ${b.y}, ${b.x} ${b.y}`
}

const model = computed(() => {
  const st = status.value || {}
  const hasCascade = session.cascade
  const cs = cascade.value || {}
  const on = hasCascade && cs.enabled
  const mode = balancer.value?.balancer || cs.balancer || 'ping'
  const observer = balancer.value ? balancer.value.observer : cs.observer
  const obs = hasCascade ? outbounds.value : []
  const alive = obs.filter((o) => o.alive === true)
  const allDead = on && obs.length > 0 && alive.length === 0 && observer
  const serviceUp = st.service === 'active' && st.interface_up !== false
  let list = enriched.value
  if (props.onlineOnly) list = list.filter((c) => c.hs === 'online')

  // клиенты отдельными узлами или группами по маршруту
  const cat = (c) => {
    const e = c.route.effective
    return e.target === 'outbound' ? `ob:${e.outbound}` : e.target
  }
  let items
  if (list.length <= props.maxClients) {
    items = list.map((c) => ({ kind: 'client', c, cat: cat(c) }))
  } else {
    const g = new Map()
    const singles = []
    for (const c of list) {
      if (c.route.effective.reason === 'fallback') { singles.push({ kind: 'client', c, cat: cat(c) }); continue }
      const k = cat(c)
      if (!g.has(k)) g.set(k, [])
      g.get(k).push(c)
    }
    items = []
    for (const [k, cs2] of g) {
      if (cs2.length <= 3) cs2.forEach((c) => items.push({ kind: 'client', c, cat: k }))
      else items.push({ kind: 'group', cat: k, members: cs2, online: cs2.filter((c) => c.hs === 'online').length })
    }
    items.push(...singles)
  }

  const rowC = props.compact ? 40 : 46
  const rowO = props.compact ? 50 : 62
  const top = 46
  const hC = Math.max(1, items.length) * rowC
  const hO = Math.max(1, obs.length) * rowO
  const inner = Math.max(hC, on || hasCascade ? hO + 70 : 0, props.compact ? 120 : 180)
  const H = inner + top + 34
  const nodes = []
  const edges = []
  const id = (s) => s

  const server = { id: 'server', type: 'server', x: COL.server, y: top + inner / 2, cls: serviceUp ? '' : 'down',
    label: st.wan_iface ? (session.package.startsWith('awg') ? 'awg0' : 'wg0') : t('t.server'),
    sub: st.endpoint ? `${st.endpoint}:${st.port}` : '', to: '/server',
    tip: { title: t('t.server'), lines: [st.endpoint ? `${st.endpoint}:${st.port}` : '', serviceUp ? t('running') : t('t.stopped')] } }
  nodes.push(server)

  // интернет
  const netVia = hasCascade ? { id: 'net-via', type: 'net', x: COL.net, y: top + (obs.length ? hO / 2 : inner / 2) - (obs.length ? 0 : 30),
    cls: allDead ? 'blocked' : on ? '' : 'off', label: t('t.internet'), sub: t('t.viaOutbounds'),
    tip: { title: t('t.internet'), lines: [allDead ? t('t.allDead') : t('t.viaOutbounds')] } } : null
  const anyDirect = items.some((it) => it.cat === 'direct')
  const netDirect = { id: 'net-direct', type: 'net', x: COL.net, y: hasCascade ? top + inner - 10 : top + inner / 2,
    cls: '', label: t('t.internet'), sub: hasCascade ? t('t.direct') : '',
    tip: { title: t('t.internet'), lines: [t('t.seesServer')] } }

  // балансер и outbound'ы
  // балансер рисуется только при включённом каскаде: иначе он ни к чему не относится и перекрывает путь «напрямую»
  const bal = on ? { id: 'bal', type: 'bal', x: COL.bal, y: top + (obs.length ? hO / 2 : inner / 2),
    cls: !on ? 'off' : allDead ? 'bad' : !observer ? 'warn' : '', label: t('modes.' + mode), to: '/cascade',
    sub: !on ? t('off') : !observer ? t('t.noObserver') : mode === 'random' || mode === 'roundrobin' ? t('t.perConn') : t('t.balancer'),
    tip: { title: t('balancer'), lines: [t('modes.' + mode), on ? t('modeHint.' + mode) : t('t.cascadeOff')] } } : null
  if (bal) nodes.push(bal)
  const obNodes = {}
  obs.forEach((o, i) => {
    const state = obHealth(o, observer)
    const n = { id: `ob:${o.name}`, type: 'ob', x: COL.ob, y: top + rowO / 2 + i * rowO, o, state,
      cls: `${state}${on ? '' : ' off'}`, label: o.name, mark: state === 'alive' ? '' : state === 'dead' ? '✕' : state === 'warn' ? '!' : '?',
      sub: !o.up ? t('notUp') : state === 'alive' ? (o.latency_ms != null ? `${o.latency_ms} ms` : t('alive')) : t(state === 'dead' ? 'dead' : state === 'warn' ? 'probesFailShort' : 'unknown'),
      star: on && mode === 'ping' && o.selected, to: `/cascade`, query: { ob: o.name },
      tip: { title: o.name, lines: [`${o.kind.toUpperCase()} · ${o.endpoint}${o.country ? ' · ' + countryName(o.country, prefs.lang) : ''}`, state === 'alive' ? `${t('alive')}${o.latency_ms != null ? ', ' + o.latency_ms + ' ms' : ''}` : state === 'warn' ? t('probesFailHint') : t(state === 'dead' ? 'dead' : 'unknown'),
        o.share_pct != null ? `${t('share')}: ${o.share_pct}%` : '', t('t.seesOutbound', o.name)] } }
    obNodes[o.name] = n
    nodes.push(n)
    const live = on && state === 'alive'
    const sel = live && (mode !== 'ping' || o.selected)
    const w = mode === 'load' && on && o.share_pct != null ? 1 + 5 * (o.share_pct / 100) : null
    if (bal) edges.push({ id: `e:bal:${o.name}`, d: curve(bal, n), cls: !on ? 'off' : state === 'dead' ? 'dead' : sel ? 'live' : '', w, flow: sel })
    if (on) edges.push({ id: `e:${o.name}:net`, d: curve({ x: n.x + 112, y: n.y }, netVia), cls: !on ? 'off' : state === 'dead' ? 'dead' : sel ? 'live' : '', flow: sel })
  })
  if (netVia) nodes.push(netVia)
  if (bal) edges.push({ id: 'e:srv:bal', d: curve(server, bal), cls: on ? (allDead ? 'dead' : 'live') : 'off', flow: on && !allDead })
  const directUsed = !hasCascade || !on || anyDirect
  if (directUsed) {
    nodes.push(netDirect)
    edges.push({ id: 'e:srv:direct', d: curve(server, netDirect), cls: hasCascade ? 'direct' : 'live', flow: true })
  }

  // клиенты
  items.forEach((it, i) => {
    const y = top + rowC / 2 + i * rowC + (inner - hC) / 2
    let n
    if (it.kind === 'client') {
      const c = it.c
      const e = c.route.effective
      n = { id: `c:${c.name}`, type: 'client', x: COL.client, y, cls: c.hs, label: c.name, ini: initials(c.name),
        sub: c.ip, to: `/clients/${encodeURIComponent(c.name)}`,
        tip: { title: c.name, lines: [`${t('hs.' + c.hs)}${c.latest_handshake ? ' · ' + ago(c.latest_handshake) : ''}`,
          `↓ ${bytes(c.tx_bytes)} ↑ ${bytes(c.rx_bytes)}`,
          e.target === 'outbound' ? t('t.seesOutbound', e.outbound) : e.target === 'direct' ? t('t.seesServer') : e.target === 'blocked' ? t('t.blocked') : t('t.viaOutbounds')] } }
    } else {
      const label = it.cat === 'cascade' ? t('routeMode.cascade') : it.cat === 'direct' ? t('routeMode.direct') : it.cat === 'blocked' ? t('t.blocked') : `→ ${it.cat.slice(3)}`
      n = { id: `g:${it.cat}`, type: 'group', x: COL.client, y, cls: it.online ? 'online' : '', label, ini: String(it.members.length),
        sub: t('t.group', it.members.length, it.online), to: '/clients', query: { route: it.cat },
        tip: { title: label, lines: [t('t.group', it.members.length, it.online)] } }
    }
    nodes.push(n)
    const active = it.kind === 'client' ? it.c.hs === 'online' : it.online > 0
    const kind = it.cat.startsWith('ob:') ? 'pin' : it.cat === 'direct' && hasCascade ? 'direct' : it.cat === 'blocked' ? 'dead' : it.cat === 'cascade' && on ? 'casc' : ''
    edges.push({ id: `e:${n.id}`, d: curve(n, server), cls: `${kind} ${active ? 'live' : ''}`, flow: active && kind !== 'dead' })
    // путь для подсветки
    const ids = [n.id, `e:${n.id}`, 'server']
    if (it.cat === 'cascade' && bal) {
      ids.push('e:srv:bal', 'bal', 'net-via')
      for (const o of obs) if (o.alive) ids.push(`ob:${o.name}`, `e:bal:${o.name}`, `e:${o.name}:net`)
    } else if (it.cat.startsWith('ob:')) {
      const ob = it.cat.slice(3)
      ids.push(`ob:${ob}`, `e:pin:${ob}`, `e:${ob}:net`, 'net-via')
    } else if (it.cat === 'direct') ids.push('e:srv:direct', 'net-direct')
    n.path = ids
  })
  // закреплённые: ребро сервер → outbound в обход балансера
  const pinned = new Set(items.filter((it) => it.cat.startsWith('ob:')).map((it) => it.cat.slice(3)))
  for (const name of pinned) {
    const o = obNodes[name]
    if (o) edges.push({ id: `e:pin:${name}`, d: `M${server.x} ${server.y} C${server.x + 120} ${server.y}, ${o.x - 160} ${o.y + 18}, ${o.x} ${o.y}`, cls: `pin ${o.state === 'alive' ? 'live' : 'dead'}`, flow: o.state === 'alive' })
  }
  if (!items.length) nodes.push({ id: 'ghost', type: 'ghost', x: COL.client, y: top + inner / 2, label: t('t.noClients'), to: '/clients', query: { add: 1 } })

  let flows = 0
  for (const e of edges) { if (e.flow && flows < 15 && !e.cls.includes('off') && !e.cls.includes('dead')) flows++; else e.flow = false }
  return { H, nodes, edges, on, allDead, obsCount: obs.length, items, hasCascade, alive: alive.length, server, mode }
})

function enter(n, ev) {
  const box = wrap.value.getBoundingClientRect()
  const r = ev.currentTarget.getBoundingClientRect()
  const ids = new Set(n.path || [n.id])
  hover.value = { ids, tip: n.tip, x: Math.min(r.left - box.left + r.width / 2, box.width - 270), y: r.bottom - box.top + 8 }
}
function leave() { hover.value = null }
function open(n) { if (n.to) go(n.to, n.query) }
const hl = (id) => hover.value && hover.value.ids.has(id)

// для вертикального потока
const flowClients = computed(() => {
  const l = enriched.value
  return { total: l.length, online: l.filter((c) => c.hs === 'online').length,
    pinned: l.filter((c) => c.route.effective.target === 'outbound').length, direct: l.filter((c) => c.route.effective.target === 'direct').length }
})
</script>

<template>
  <div ref="wrap" class="topo" :class="{ focus: hover }">
    <!-- узкая ширина: вертикальный поток -->
    <div v-if="narrow" class="vflow">
      <a class="vnode" href="#/clients">
        <span class="dot" :class="flowClients.online ? 'ok' : ''"></span>
        <b>{{ t('clients') }}</b><span class="muted">{{ flowClients.total }} · {{ flowClients.online }} {{ t('online') }}</span>
      </a>
      <i class="vline"></i>
      <a class="vnode server" href="#/server" :class="model.server.cls"><b>{{ model.server.label }}</b><span>{{ model.server.sub }}</span></a>
      <template v-if="model.hasCascade">
        <i class="vline" :class="{ off: !model.on }"></i>
        <a class="vnode" href="#/cascade" :class="{ off: !model.on }"><b>{{ model.on ? t('balancer') : t('cascade') }}</b><span class="muted">{{ model.on ? t('modes.' + model.mode) + ' · ' + t('aliveOf', model.alive, model.obsCount) : t('off') }}</span></a>
        <i class="vline" :class="{ off: !model.on }"></i>
        <div class="vobs">
          <a v-for="n in model.nodes.filter((x) => x.type === 'ob')" :key="n.id" class="vob" :class="n.cls" :href="'#/cascade?ob=' + encodeURIComponent(n.label)">
            <span class="dot" :class="n.state === 'alive' ? 'ok' : n.state === 'dead' ? 'bad' : ''"></span>{{ n.label }}<span v-if="n.star">★</span>
            <span class="muted small">{{ n.sub }}</span>
          </a>
        </div>
      </template>
      <i class="vline"></i>
      <div class="vnode net" :class="{ blocked: model.allDead }"><b>{{ t('t.internet') }}</b><span class="muted">{{ model.allDead ? t('t.allDead') : model.on ? t('t.viaOutbounds') : t('t.seesServer') }}</span></div>
    </div>

    <!-- схема -->
    <svg v-else :viewBox="`0 0 ${W} ${model.H}`" role="group" :aria-label="t('topology')">
      <g class="cols" aria-hidden="true">
        <text :x="COL.client" y="18" text-anchor="middle" class="label-col">{{ t('clients') }}</text>
        <text :x="COL.server" y="18" text-anchor="middle" class="label-col">{{ t('t.server') }}</text>
        <text v-if="model.on" :x="COL.bal" y="18" text-anchor="middle" class="label-col">{{ t('balancer') }}</text>
        <text v-if="model.hasCascade" :x="COL.ob" y="18" text-anchor="middle" class="label-col">{{ t('outbounds') }}</text>
        <text :x="COL.net" y="18" text-anchor="middle" class="label-col">{{ t('t.internet') }}</text>
      </g>
      <g>
        <template v-for="e in model.edges" :key="e.id">
          <path class="edge" :class="[e.cls, { hl: hl(e.id) }]" :d="e.d" :style="e.w ? { strokeWidth: e.w } : null" />
          <path v-if="e.flow" class="edge flow" :class="[e.cls.includes('pin') ? 'pin' : '', { hl: hl(e.id) }]" :d="e.d" />
        </template>
      </g>
      <g v-for="n in model.nodes" :key="n.id" class="node" :class="[n.cls, { hl: hl(n.id) }]" tabindex="0" role="link"
         :aria-label="[n.label, n.sub].filter(Boolean).join(', ')"
         @mouseenter="enter(n, $event)" @mouseleave="leave" @focus="enter(n, $event)" @blur="leave"
         @click="open(n)" @keydown.enter="open(n)">
        <template v-if="n.type === 'client' || n.type === 'group'">
          <circle :cx="n.x" :cy="n.y" r="15" :class="n.type === 'group' ? 'group' : 'c-ring'" />
          <text :x="n.x" :y="n.y + 4" text-anchor="middle" class="initials">{{ n.ini }}</text>
          <text :x="n.x - 24" :y="n.y" text-anchor="end">{{ n.label }}</text>
          <text :x="n.x - 24" :y="n.y + 15" text-anchor="end" class="sub">{{ n.sub }}</text>
        </template>
        <template v-else-if="n.type === 'ghost'">
          <circle :cx="n.x" :cy="n.y" r="15" class="c-ring never" />
          <text :x="n.x" :y="n.y + 5" text-anchor="middle" class="initials">+</text>
          <text :x="n.x" :y="n.y + 36" text-anchor="middle">{{ n.label }}</text>
        </template>
        <template v-else-if="n.type === 'server'">
          <rect :x="n.x - 62" :y="n.y - 28" width="124" height="56" rx="14" class="server" />
          <text :x="n.x" :y="n.y - 3" text-anchor="middle" class="server-t">{{ n.label }}</text>
          <text :x="n.x" :y="n.y + 14" text-anchor="middle" class="server-s">{{ n.sub }}</text>
        </template>
        <template v-else-if="n.type === 'bal'">
          <rect :x="n.x - 64" :y="n.y - 24" width="128" height="48" rx="24" class="bal" />
          <text :x="n.x" :y="n.y - 2" text-anchor="middle">⚖ {{ n.label }}</text>
          <text :x="n.x" :y="n.y + 14" text-anchor="middle" class="sub">{{ n.sub }}</text>
        </template>
        <template v-else-if="n.type === 'ob'">
          <circle :cx="n.x" :cy="n.y" r="13" class="ob" />
          <text v-if="n.mark" :x="n.x" :y="n.y + 4" text-anchor="middle" class="ob-mark">{{ n.mark }}</text>
          <image v-if="n.o.country" :href="`flags/${n.o.country.toLowerCase()}.png`" :x="n.x + 22" :y="n.y - 12" width="16" height="12" class="flag-img"><title>{{ countryName(n.o.country, prefs.lang) }}</title></image>
          <path v-else :d="GLOBE" :transform="`translate(${n.x + 23} ${n.y - 13}) scale(0.58)`" class="globe-ic"><title>{{ t('geoNone') }}</title></path>
          <text :x="n.x + 43" :y="n.y - 1">{{ n.label }}<tspan v-if="n.star" class="star"> ★</tspan></text>
          <text :x="n.x + 22" :y="n.y + 15" class="sub">{{ n.o.kind.toUpperCase() }} · {{ n.sub }}</text>
        </template>
        <template v-else-if="n.type === 'net'">
          <circle :cx="n.x" :cy="n.y" r="20" class="net" />
          <path :transform="`translate(${n.x - 10} ${n.y - 10}) scale(.84)`" class="net-i" d="M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20M2 12h20M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" fill="none" stroke="currentColor" stroke-width="2" />
          <text v-if="n.sub" :x="n.x" :y="n.y + 36" text-anchor="middle" class="sub">{{ n.cls === 'blocked' ? '⊘ ' + t('t.blocked') : n.sub }}</text>
        </template>
      </g>
    </svg>

    <div v-if="hover && hover.tip && !narrow" class="tip" :style="{ left: hover.x + 'px', top: hover.y + 'px' }">
      <b>{{ hover.tip.title }}</b>
      <div v-for="(l, i) in hover.tip.lines.filter(Boolean)" :key="i">{{ l }}</div>
    </div>
    <p class="sr-only">{{ t('clients') }}: {{ model.items.length }}; {{ t('outbounds') }}: {{ model.obsCount }}</p>
  </div>
</template>

<style>
.topo .label-col { fill: var(--muted); font-size: 11px; letter-spacing: .06em; text-transform: uppercase; }
.topo .net-i { color: var(--muted); }
.topo .node.off { opacity: .45; }
.vflow { display: flex; flex-direction: column; align-items: stretch; gap: 0; }
.vnode { display: flex; flex-direction: column; gap: 2px; padding: 10px 14px; border-radius: 14px; border: 1px solid var(--line-strong); background: var(--solid); color: var(--text); }
.vnode:first-child { flex-direction: row; align-items: center; gap: 8px; flex-wrap: wrap; }
.vnode.server { background: var(--accent); color: var(--on-accent); border-color: var(--accent); }
.vnode.server.down { background: var(--bad); border-color: var(--bad); }
.vnode.off, .vobs .off { opacity: .5; }
.vnode.net.blocked { border-color: var(--bad); }
.vline { display: block; width: 2px; height: 18px; margin: 0 auto; background: var(--accent); }
.vline.off { background: var(--line-strong); }
.vobs { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
.vob { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; padding: 9px 12px; border-radius: 12px; border: 1px solid var(--line-strong); background: var(--solid); color: var(--text); }
.vob.dead { border-color: color-mix(in srgb, var(--bad) 50%, transparent); }
</style>
