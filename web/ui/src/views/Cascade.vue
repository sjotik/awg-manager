<script setup>
// Каскад: включение, балансер и пробы, outbound'ы (карточки в A, таблица в B), добавление и удаление
import { computed, reactive, ref } from 'vue'
import { t, bytes, ago, prefs } from '../i18n.js'
import { api } from '../api.js'
import { route, setQuery, href } from '../router.js'
import { cascade, balancer, outbounds, enriched, routeSupported, refresh, obHealth } from '../store.js'
import { ask, attempt, notify, useDirtyGuard, confirmLeave } from '../ui.js'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import Topology from '../components/Topology.vue'
import Flag, { countryName, countryList } from '../components/Flag.vue'

const props = defineProps({ table: Boolean, showMap: Boolean })
const busy = ref('')
const on = computed(() => !!cascade.value?.enabled)
const mode = computed(() => balancer.value?.balancer || cascade.value?.balancer || 'ping')
const pinned = (name) => enriched.value.filter((c) => c.route.mode === 'outbound' && c.route.outbound === name)
const stateOf = (o) => obHealth(o, balancer.value?.observer)
const stateText = (o) => (!o.up ? t('notUp') : t({ alive: 'alive', dead: 'dead', warn: 'probesFail', unknown: 'unknown' }[stateOf(o)]))
// вид карточки: зелёная — работает, красная — не отвечает или не поднят, жёлтая — данных о живости нет
const look = (o) => (stateOf(o) === 'unknown' ? 'warn' : stateOf(o))

async function toggle() {
  let body
  if (on.value) {
    if (routeSupported.value) {
      const choices = [['direct', t('routeMode.direct'), t('toDirect')], ...outbounds.value.map((o) => [o.name, `→ ${o.name}`, stateText(o)])]
      const to = await ask(t('cascadeOffQ'), { choices })
      if (!to) return
      body = { state: 'off', to }
    } else {
      if (!(await ask(t('cascadeOffQ').split('.')[0] + '?', { danger: true }))) return
      body = { state: 'off' }
    }
  } else {
    if (!(await ask(t('cascadeOnQ')))) return
    body = { state: 'on' }
  }
  busy.value = 'toggle'
  await attempt(() => api('cascade', { method: 'POST', body }), t('done'))
  busy.value = ''
  refresh()
}
async function setMode(m) {
  if (m === mode.value) return
  busy.value = 'mode'
  await attempt(() => api('balancer', { method: 'POST', body: { mode: m } }), t('done'))
  busy.value = ''
  refresh()
}

// пробы — форма с «Сохранить»
// адреса проб: по одному в строку ввода, «+» переносит тегом в список; × у тега удаляет; «Сохранить» — всё сразу
const probes = reactive({ value: null })        // null — без правок; иначе массив
const probesInfo = ref(false)
function showProbes() { probesInfo.value = true; document.querySelector('.probes')?.scrollIntoView({ behavior: 'smooth', block: 'center' }) }
const probeNew = ref('')
const MAX_PROBES = 4
const IPV4 = /^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$/
const HOSTNAME = /^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))*\.[a-z][a-z0-9-]{0,62}(?<!-)$/
const savedProbes = () => balancer.value?.probe_targets || []
const probeList = computed(() => probes.value ?? savedProbes())
const probeErr = computed(() => {
  const v = probeNew.value.trim().toLowerCase()
  if (!v) return ''
  if (!IPV4.test(v) && !HOSTNAME.test(v)) return t('probeBad')
  if (probeList.value.includes(v)) return t('probeDup')
  return probeList.value.length >= MAX_PROBES ? t('probeMax', MAX_PROBES) : ''
})
function addProbe() {
  const v = probeNew.value.trim().toLowerCase()
  if (!v || probeErr.value) return
  probes.value = [...probeList.value, v]
  probeNew.value = ''
}
function dropProbe(v) { probes.value = probeList.value.filter((x) => x !== v) }
const probesDirty = () => probes.value != null && probes.value.join(',') !== savedProbes().join(',')
async function saveProbes() {
  busy.value = 'probes'
  const r = await attempt(() => api('config', { method: 'POST', body: { key: 'probe_targets', value: probes.value.join(',') } }), t('done'))
  busy.value = ''
  if (r) { probes.value = null; refresh(); setTimeout(refresh, 2500) }   // наблюдатель перепроверяет сразу — результат через 1–2 с
  return !!r
}
useDirtyGuard({ dirty: probesDirty, save: saveProbes, reset: () => (probes.value = null) })

// outbound'ы
const adding = ref(false)
const form = reactive({ name: '', conf: '' })
const NAME = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,31}$/
const RESERVED = ['cascade', 'direct', 'blocked']
const nameErr = computed(() => {
  if (!form.name) return ''
  if (!NAME.test(form.name)) return t('nameRule')
  if (RESERVED.includes(form.name.toLowerCase()) || outbounds.value.some((o) => o.name === form.name)) return '✕'
  return ''
})
async function readFile(e) {
  const f = e.target.files[0]
  if (!f) return
  form.conf = await f.text()
  if (!form.name) form.name = f.name.replace(/\.conf$/, '').replace(/[^A-Za-z0-9._-]/g, '').slice(0, 32)
}
async function addOutbound() {
  busy.value = 'add'
  const r = await attempt(() => api('outbounds', { method: 'POST', body: { ...form } }), t('done'))
  busy.value = ''
  if (!r) return false
  Object.assign(form, { name: '', conf: '' })
  adding.value = false
  refresh()
  return true
}
const addGuard = useDirtyGuard({ dirty: () => adding.value && !!(form.name || form.conf), save: addOutbound, reset: () => Object.assign(form, { name: '', conf: '' }) })
async function closeAdd() { if (await confirmLeave([addGuard])) adding.value = false }

// страна outbound'а: определяется сама (запрос изнутри туннеля, запасной путь — офлайн-база); можно задать вручную
const geoEdit = ref('')
const geoVal = ref('')
const countries = computed(() => countryList(prefs.lang))
function openGeo(o) { geoEdit.value = o.name; geoVal.value = o.country ? `${countryName(o.country, prefs.lang)} (${o.country})` : '' }
function geoCode(v) {
  const s = v.trim()
  const m = s.match(/\(([A-Za-z]{2})\)$/) || s.match(/^([A-Za-z]{2})$/)
  if (m) return m[1].toUpperCase()
  const hit = countries.value.find(([, n]) => n.toLowerCase() === s.toLowerCase())
  return hit ? hit[0] : ''
}
const geoErr = computed(() => (geoVal.value.trim() && !geoCode(geoVal.value) ? t('geoBad') : ''))
async function saveGeo(o, auto) {
  const country = auto ? 'auto' : geoCode(geoVal.value)
  if (!country) return
  busy.value = 'geo:' + o.name
  const r = await attempt(() => api(`outbounds/${o.name}/geo`, { method: 'POST', body: { country } }), t('done'))
  busy.value = ''
  if (r) { geoEdit.value = ''; refresh(); if (auto) setTimeout(refresh, 8000) }
}

// переименование: туннель и служба по номеру (obN) не трогаются, закреплённые клиенты остаются за outbound'ом
const renaming = ref('')
const renameTo = ref('')
function openRename(o) { renaming.value = o.name; renameTo.value = o.name }
const renameErr = computed(() => {
  const v = renameTo.value
  if (!v || v === renaming.value) return ''
  if (!NAME.test(v)) return t('nameRule')
  if (RESERVED.includes(v.toLowerCase())) return t('obNameReserved')
  if (outbounds.value.some((o) => o.name === v)) return t('obNameTaken')
  return ''
})
async function saveRename(o) {
  const v = renameTo.value
  if (!v || v === o.name || renameErr.value) { renaming.value = ''; return }
  busy.value = 'rn:' + o.name
  const r = await attempt(() => api(`outbounds/${o.name}/rename`, { method: 'POST', body: { new: v } }), t('done'))
  busy.value = ''
  if (r) { renaming.value = ''; if (focused.value === o.name) setQuery({ ob: v }); refresh() }
}

async function removeOb(o) {
  const p = pinned(o.name)
  if (p.length) {          // CLI откажет; сразу говорим, кто держит outbound, и даём ссылку
    notify(`${o.name}: ${t('pinnedN', p.length)} — ${p.map((c) => c.name).join(', ')}`, true)
    setQuery({})
    location.hash = href('/clients', { route: `ob:${o.name}` })
    return
  }
  if (!(await ask(t('removeObQ', o.name), { danger: true }))) return
  busy.value = 'rm:' + o.name
  try {
    await api(`outbounds/${o.name}`, { method: 'DELETE' })
    notify(t('done'))
  } catch (e) {
    const names = e.data?.clients || e.data?.pinned_clients
    notify(e.message, true)
    if (names && names.length) location.hash = href('/clients', { route: `ob:${o.name}` })
  }
  busy.value = ''
  refresh()
}
const focused = computed(() => route.query.ob || null)
</script>

<template>
  <div class="stack">
    <section class="card">
      <div class="row between">
        <div class="row">
          <h2 class="m0">{{ t('cascade') }}</h2>
          <span class="pill" :class="on ? (cascade?.rules_ok ? 'ok' : 'bad') : ''">{{ on ? t('on') : t('off') }}</span>
          <span v-if="on" class="muted">{{ t('aliveOf', cascade.outbounds_alive ?? '…', cascade.outbounds_total) }}</span>
        </div>
        <button class="btn" :class="[on ? 'danger' : 'primary', { busy: busy === 'toggle' }]" :disabled="!!busy || (!on && !outbounds.length)" @click="toggle">
          {{ on ? t('turnOff') : t('turnOn') }}
        </button>
      </div>
      <div class="bal">
        <span class="label">{{ t('balancer') }}</span>
        <div class="seg">
          <button v-for="m in ['ping', 'random', 'roundrobin', 'load']" :key="m" :class="{ on: mode === m }" :disabled="!!busy" @click="setMode(m)">{{ t('modes.' + m) }}</button>
        </div>
        <p class="muted m0">{{ t('modeHint.' + mode) }}</p>
        <div class="field probes">
          <label class="row nowrap">{{ t('probes') }}
            <button type="button" class="help" :aria-label="t('probesHelp')" @click="probesInfo = !probesInfo">?</button></label>
          <p v-if="probesInfo" class="hint help-text">{{ t('probesHelp') }}</p>
          <div class="row nowrap">
            <input v-model="probeNew" class="input mono grow" :placeholder="t('probePlaceholder')" :class="{ invalid: probeErr }"
                   autocomplete="off" spellcheck="false" @keydown.enter.prevent="addProbe" />
            <button type="button" class="btn icon" :aria-label="t('probeAdd')" :data-tip="t('probeAdd')" :disabled="!probeNew.trim() || !!probeErr" @click="addProbe"><Icon name="plus" :size="18" /></button>
          </div>
          <span v-if="probeErr" class="error">{{ probeErr }}</span>
          <div class="tags">
            <span v-for="p in probeList" :key="p" class="tag mono">{{ p }}
              <button type="button" :aria-label="t('probeRemove', p)" :disabled="probeList.length <= 1" :title="probeList.length <= 1 ? t('probeLast') : ''" @click="dropProbe(p)"><Icon name="x" :size="13" /></button>
            </span>
          </div>
          <div v-if="probesDirty()" class="row">
            <button class="btn primary" :class="{ busy: busy === 'probes' }" :disabled="!probeList.length" @click="saveProbes">{{ t('save') }}</button>
            <button class="btn" @click="probes.value = null">{{ t('discard') }}</button>
          </div>
        </div>
      </div>
    </section>

    <section v-if="showMap" class="card"><Topology /></section>

    <section class="card" :class="{ flush: table }">
      <div class="row between" :class="{ 'card-head': table }">
        <h2 class="m0">{{ t('outbounds') }}</h2>
        <button class="btn primary sm" @click="adding = true"><Icon name="plus" :size="16" />{{ t('addOutbound') }}</button>
      </div>
      <div v-if="!outbounds.length" class="empty">{{ t('noOutbounds') }}</div>
      <div v-else-if="!table" class="ob-grid">
        <article v-for="o in outbounds" :key="o.name" class="ob-card" :class="['is-' + look(o), { focus: focused === o.name, off: !on }]">
          <div class="row between nowrap">
            <div class="row nowrap grow">
              <span class="ob-state" :title="stateOf(o) === 'warn' ? t('probesFailHint') : t('obState.' + look(o))" :aria-label="t('obState.' + look(o))">
                <Icon :name="look(o) === 'alive' ? 'check' : look(o) === 'dead' ? 'x' : 'alert'" :size="14" />
              </span>
              <form v-if="renaming === o.name" class="rn-edit" @submit.prevent="saveRename(o)">
                <input v-model="renameTo" class="input" maxlength="32" :class="{ invalid: renameErr }" :aria-label="t('newName')" autofocus @keydown.esc="renaming = ''" />
                <button class="btn sm primary icon" :disabled="!!renameErr || busy === 'rn:' + o.name" :aria-label="t('save')" :data-tip="t('save')"><Icon name="check" :size="14" /></button>
                <button type="button" class="btn sm ghost icon" :aria-label="t('cancel')" @click="renaming = ''"><Icon name="x" :size="14" /></button>
              </form>
              <template v-else>
                <b class="ellipsis">{{ o.name }}</b>
                <button class="btn ghost sm icon rn-btn" :aria-label="t('rename')" :data-tip="t('renameOb')" @click="openRename(o)"><Icon name="edit" :size="13" /></button>
              </template>
              <span class="pill">{{ o.kind.toUpperCase() }}</span>
              <span v-if="on && o.selected && mode === 'ping'" class="pill accent">★ {{ t('selectedOb') }}</span>
            </div>
            <button class="btn ghost sm icon" :class="{ busy: busy === 'rm:' + o.name }" :aria-label="t('remove')" :title="t('remove')" @click="removeOb(o)"><Icon name="trash" :size="16" /></button>
          </div>
          <div class="ob-metrics">
            <div><span class="label">{{ t('state') }}</span><b :title="stateOf(o) === 'warn' ? t('probesFailHint') : ''">{{ stateText(o) }}</b></div>
            <div><span class="label">{{ t('latency') }}</span><b>{{ o.latency_ms != null ? o.latency_ms + ' ms' : '—' }}</b></div>
            <div><span class="label">{{ t('share') }}</span><b>{{ o.share_pct != null ? o.share_pct + '%' : '—' }}</b></div>
            <div><span class="label">{{ t('handshake') }}</span><b>{{ ago(o.latest_handshake) }}</b></div>
          </div>
          <span v-if="renaming === o.name && renameErr" class="error">{{ renameErr }}</span>
          <p v-if="stateOf(o) === 'warn'" class="ob-why small">
            <Icon name="alert" :size="14" />
            <span>{{ t('probesFailCard') }} <a href="#" @click.prevent="showProbes">{{ t('probesCheck') }}</a></span>
          </p>
          <div class="row between small muted">
            <span class="row nowrap ob-ep">
              <span class="mono ellipsis">{{ o.endpoint }}</span>
              <button class="geo-btn" :class="{ none: !o.country }" :data-tip="o.country ? countryName(o.country, prefs.lang) + (o.country_src === 'manual' ? ' · ' + t('geoManual') : '') + ' — ' + t('geoChange') : t('geoNone')" @click="openGeo(o)">
                <Flag v-if="o.country" :cc="o.country" :size="18" /><Icon v-else name="globe" :size="14" />
              </button>
            </span>
            <span>↓ {{ bytes(o.rx_bytes) }} ↑ {{ bytes(o.tx_bytes) }}</span>
          </div>
          <form v-if="geoEdit === o.name" class="geo-edit" @submit.prevent="saveGeo(o, false)">
            <input v-model="geoVal" class="input grow" :class="{ invalid: geoErr }" :list="'geo-list-' + o.name" :placeholder="t('geoPlaceholder')" autofocus @keydown.esc="geoEdit = ''" />
            <datalist :id="'geo-list-' + o.name"><option v-for="[cc, n] in countries" :key="cc" :value="`${n} (${cc})`" /></datalist>
            <button class="btn sm primary" :disabled="!geoCode(geoVal) || busy === 'geo:' + o.name">{{ t('save') }}</button>
            <button type="button" class="btn sm ghost" :disabled="o.country_src !== 'manual'" :data-tip="t('geoAutoHint')" @click="saveGeo(o, true)">{{ t('geoAuto') }}</button>
            <button type="button" class="btn sm ghost icon" :aria-label="t('cancel')" @click="geoEdit = ''"><Icon name="x" :size="14" /></button>
            <span v-if="geoErr" class="error">{{ geoErr }}</span>
          </form>
          <a v-if="pinned(o.name).length" class="small" :href="href('/clients', { route: 'ob:' + o.name })">{{ t('pinnedN', pinned(o.name).length) }} →</a>
        </article>
      </div>
      <div v-else class="table-wrap">
        <table class="t">
          <thead><tr><th>{{ t('name') }}</th><th>{{ t('state') }}</th><th class="num">{{ t('latency') }}</th><th class="num hide-sm">{{ t('share') }}</th>
            <th class="hide-sm">Endpoint</th><th class="hide-sm">{{ t('handshake') }}</th><th class="num hide-sm">↓ / ↑</th><th></th></tr></thead>
          <tbody>
            <tr v-for="o in outbounds" :key="o.name" :class="{ selected: focused === o.name }">
              <td><form v-if="renaming === o.name" class="rn-edit" @submit.prevent="saveRename(o)">
                  <input v-model="renameTo" class="input" maxlength="32" :class="{ invalid: renameErr }" :aria-label="t('newName')" :title="renameErr" autofocus @keydown.esc="renaming = ''" />
                  <button class="btn sm primary icon" :disabled="!!renameErr || busy === 'rn:' + o.name" :aria-label="t('save')"><Icon name="check" :size="14" /></button>
                  <button type="button" class="btn sm ghost icon" :aria-label="t('cancel')" @click="renaming = ''"><Icon name="x" :size="14" /></button>
                </form>
                <template v-else><b>{{ o.name }}</b> <button class="btn ghost sm icon rn-btn" :aria-label="t('rename')" :data-tip="t('renameOb')" @click.stop="openRename(o)"><Icon name="edit" :size="13" /></button></template>
                <span class="pill">{{ o.kind.toUpperCase() }}</span>
                <a v-if="pinned(o.name).length" class="small" :href="href('/clients', { route: 'ob:' + o.name })"> {{ t('pinnedN', pinned(o.name).length) }}</a></td>
              <td><span class="pill" :class="{ alive: 'ok', dead: 'bad', warn: 'warn' }[stateOf(o)] || ''" :title="stateOf(o) === 'warn' ? t('probesFailHint') : ''">{{ stateText(o) }}</span>
                <span v-if="on && o.selected && mode === 'ping'" class="pill accent">★</span></td>
              <td class="num">{{ o.latency_ms != null ? o.latency_ms + ' ms' : '—' }}</td>
              <td class="num hide-sm">{{ o.share_pct != null ? o.share_pct + '%' : '—' }}</td>
              <td class="mono hide-sm"><Flag v-if="o.country" :cc="o.country" :size="16" /> {{ o.endpoint }}</td>
              <td class="hide-sm muted">{{ ago(o.latest_handshake) }}</td>
              <td class="num hide-sm">{{ bytes(o.rx_bytes) }} / {{ bytes(o.tx_bytes) }}</td>
              <td class="num"><button class="btn ghost sm icon" :aria-label="t('remove')" @click.stop="removeOb(o)"><Icon name="trash" :size="16" /></button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <Modal v-if="adding" :title="t('addOutbound')" wide @close="closeAdd">
      <div class="field">
        <label>{{ t('name') }}</label>
        <input v-model.trim="form.name" class="input" maxlength="32" :placeholder="t('namePh')" :class="{ invalid: nameErr }" />
        <span v-if="nameErr && nameErr !== '✕'" class="error">{{ nameErr }}</span>
      </div>
      <div class="field">
        <div class="row between"><label>{{ t('obConf') }}</label>
          <label class="btn sm">{{ t('fromFile') }}<input type="file" accept=".conf,text/plain" class="hidden" @change="readFile" /></label></div>
        <textarea v-model="form.conf" class="input" spellcheck="false" placeholder="[Interface]&#10;PrivateKey = …&#10;Address = …&#10;&#10;[Peer]&#10;PublicKey = …&#10;Endpoint = vpn.example.com:51820"></textarea>
      </div>
      <template #foot>
        <button class="btn" @click="closeAdd">{{ t('cancel') }}</button>
        <button class="btn primary" :class="{ busy: busy === 'add' }" :disabled="!!busy || !form.name || !!nameErr || !form.conf.trim()" @click="addOutbound">{{ t('save') }}</button>
      </template>
    </Modal>
  </div>
</template>

<style>
.m0 { margin: 0; }
.bal { display: flex; flex-direction: column; gap: 10px; margin-top: 16px; }
.probes { margin: 4px 0 0; max-width: 560px; }
.ob-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; margin-top: 14px; }
.rn-edit { display: flex; align-items: center; gap: 4px; min-width: 0; }
.rn-edit .input { height: 30px; width: 150px; font-weight: 600; }
.btn.rn-btn { width: auto; height: auto; min-width: 0; padding: 3px; margin-left: -2px; opacity: .3; transition: opacity .12s; }
.ob-card:hover .rn-btn, tr:hover .rn-btn, .rn-btn:focus-visible { opacity: .75; } .btn.rn-btn:hover { opacity: 1; }
.ob-ep { gap: 8px; min-width: 0; }
.geo-btn { display: inline-flex; align-items: center; padding: 2px 3px; border: 1px solid transparent; border-radius: 5px; background: none; color: var(--muted); cursor: pointer; flex: none; }
.geo-btn:hover { border-color: var(--line-strong); background: var(--hover, transparent); }
.geo-btn.none { opacity: .55; } .geo-btn.none:hover { opacity: 1; }
.geo-edit { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.geo-edit .input { min-width: 180px; height: 32px; }
.geo-edit .error { flex-basis: 100%; }
.ob-card { border: 1px solid var(--line-strong); border-radius: 14px; padding: 14px; display: flex; flex-direction: column; gap: 10px; background: var(--solid); }
.ob-card.is-alive { background: color-mix(in srgb, var(--ok) 7%, var(--solid)); border-color: color-mix(in srgb, var(--ok) 35%, transparent); }
.ob-card.is-dead { background: color-mix(in srgb, var(--bad) 8%, var(--solid)); border-color: color-mix(in srgb, var(--bad) 45%, transparent); }
.ob-card.is-warn { background: color-mix(in srgb, var(--warn) 8%, var(--solid)); border-color: color-mix(in srgb, var(--warn) 40%, transparent); }
.ob-state { flex: none; width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center; color: var(--solid); }
.is-alive .ob-state { background: var(--ok); } .is-dead .ob-state { background: var(--bad); } .is-warn .ob-state { background: var(--warn); }
.help-text { max-width: 560px; margin: 0 0 6px; }
.ob-why { display: flex; gap: 6px; align-items: flex-start; margin: 0; padding: 8px 10px; border-radius: 10px; color: var(--warn);
  background: color-mix(in srgb, var(--warn) 10%, transparent); line-height: 1.4; }
.ob-why svg { flex: none; margin-top: 2px; }
.ob-why a { color: inherit; text-decoration: underline; }
.ob-card.focus { outline: 2px solid var(--accent); }
.ob-card.off { opacity: .7; }
.ob-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 12px; }
.ob-metrics > div { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.ob-metrics .label { font-size: 10.5px; }
</style>
