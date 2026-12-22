<script setup>
// Клиенты: поиск, фильтры (на связи, маршрут), сортировка, массовые действия, карточка клиента
import { computed, reactive, ref, watch } from 'vue'
import { t } from '../i18n.js'
import { api, session } from '../api.js'
import { route, go, setQuery } from '../router.js'
import { enriched, outbounds, routeSupported, refresh, refreshStats, selfClient } from '../store.js'
import { ask, attempt, notify } from '../ui.js'
import Icon from '../components/Icon.vue'
import ClientTable from '../components/ClientTable.vue'
import ClientPanel from '../components/ClientPanel.vue'
import AddClient from '../components/AddClient.vue'
import RouteEditor from '../components/RouteEditor.vue'
import Modal from '../components/Modal.vue'
import QrModal from '../components/QrModal.vue'

const props = defineProps({ usage: Boolean, asModal: Boolean, embedded: Boolean })
if (props.usage) refreshStats()

const q = computed(() => (route.query.q || '').toLowerCase())
const status = computed(() => route.query.status || '')
const rfilter = computed(() => route.query.route || '')
const rows = computed(() => enriched.value.filter((c) => {
  if (q.value && !c.name.toLowerCase().includes(q.value) && !c.ip.includes(q.value)) return false
  if (status.value === 'online' && c.hs !== 'online') return false
  if (rfilter.value) {
    const e = c.route.effective
    const cat = e.target === 'outbound' ? `ob:${e.outbound}` : e.target
    const conf = c.route.mode === 'outbound' ? `ob:${c.route.outbound}` : c.route.mode
    if (cat !== rfilter.value && conf !== rfilter.value) return false
  }
  return true
}))

const selected = reactive(new Set())
watch(rows, (r) => { const names = new Set(r.map((c) => c.name)); for (const n of [...selected]) if (!names.has(n)) selected.delete(n) })
function toggle(n) { selected.has(n) ? selected.delete(n) : selected.add(n) }
function toggleAll(on) { selected.clear(); if (on) rows.value.forEach((c) => selected.add(c.name)) }

const openName = computed(() => (props.embedded ? route.query.c : route.parts[1]) || null)
const openClient = computed(() => enriched.value.find((c) => c.name === openName.value) || null)
const firstConfig = ref(null)
function open(c) { props.embedded ? setQuery({ c: c.name }) : go(`/clients/${encodeURIComponent(c.name)}`, route.query) }
function closePanel() { firstConfig.value = null; props.embedded ? setQuery({ c: null }) : go('/clients', route.query) }
function renamed(n) { props.embedded ? setQuery({ c: n }) : go(`/clients/${encodeURIComponent(n)}`, route.query) }

const adding = computed(() => !!route.query.add)
function created(r) { firstConfig.value = r.config; setQuery({ add: null }); open(r.client) }

const bulkRoute = ref(false)
const qrFor = ref(null)
async function copyConfig(c) {
  const r = await attempt(() => api(`clients/${c.name}/config`))
  if (!r?.config) return
  await navigator.clipboard.writeText(r.config)
  notify(t('copied'))
}
async function removeOne(c) {
  const self = selfClient.value === c.name
  if (!(await ask(t('removeQ', c.name), { danger: true, word: self ? c.name : '', warn: self ? t('selfWarn') : '' }))) return
  if (await attempt(() => api(`clients/${c.name}`, { method: 'DELETE' }), t('done'))) { selected.delete(c.name); refresh() }
}
async function bulkRemove() {
  const names = [...selected]
  const self = selfClient.value && names.includes(selfClient.value)
  const list = names.slice(0, 8).join(', ') + (names.length > 8 ? '…' : '')
  if (!(await ask(t('removeManyQ', names.length, list), { danger: true, word: self ? selfClient.value : '', warn: self ? t('selfWarn') : '' }))) return
  for (const n of names) {
    const r = await attempt(() => api(`clients/${n}`, { method: 'DELETE' }))
    if (!r) break
    selected.delete(n)
  }
  refresh()
}
const routeOptions = computed(() => [['', t('all')], ['cascade', t('routeMode.cascade')], ['direct', t('routeMode.direct')], ['blocked', t('t.blocked')],
  ...outbounds.value.map((o) => [`ob:${o.name}`, `→ ${o.name}`])])
</script>

<template>
  <div class="stack">
    <div class="page-head">
      <div class="row grow">
        <label class="search">
          <Icon name="search" :size="16" />
          <input class="input" :value="route.query.q || ''" :placeholder="t('search')" @input="setQuery({ q: $event.target.value || null })" />
        </label>
        <div class="seg">
          <button :class="{ on: !status }" @click="setQuery({ status: null })">{{ t('all') }}</button>
          <button :class="{ on: status === 'online' }" @click="setQuery({ status: 'online' })">{{ t('onlineOnly') }}</button>
        </div>
        <select v-if="session.cascade" class="input" :value="rfilter" :aria-label="t('filterRoute')" @change="setQuery({ route: $event.target.value || null })">
          <option v-for="[v, l] in routeOptions" :key="v" :value="v">{{ v ? l : t('filterRoute') + ': ' + l }}</option>
        </select>
      </div>
      <button class="btn primary" @click="setQuery({ add: 1 })"><Icon name="plus" :size="16" />{{ t('addClient') }}</button>
    </div>

    <div class="card flush">
      <ClientTable v-if="rows.length" :rows="rows" :selected="selected" :usage="usage" @open="open" @toggle="toggle" @toggle-all="toggleAll"
                   @qr="qrFor = $event.name" @copy="copyConfig" @remove="removeOne" />
      <div v-else class="empty">{{ enriched.length ? t('noMatch') : t('noClients') }}</div>
    </div>

    <div v-if="selected.size" class="bulkbar glass">
      <b>{{ t('selected', selected.size) }}</b>
      <span class="grow"></span>
      <button v-if="session.cascade" class="btn" :disabled="!routeSupported" :title="routeSupported ? '' : t('routeSoon')" @click="bulkRoute = true"><Icon name="route" :size="16" />{{ t('setRoute') }}</button>
      <button class="btn danger" @click="bulkRemove"><Icon name="trash" :size="16" />{{ t('remove') }}</button>
      <button class="btn ghost" @click="selected.clear()">{{ t('clear') }}</button>
    </div>

    <ClientPanel v-if="openClient" :key="openClient.name" :client="openClient" :as-modal="asModal" :initial-config="firstConfig"
                 @close="closePanel" @renamed="renamed" />
    <QrModal v-if="qrFor" :name="qrFor" @close="qrFor = null" />
    <AddClient v-if="adding" @close="setQuery({ add: null })" @created="created" />
    <Modal v-if="bulkRoute" :title="t('setRoute') + ' · ' + t('selected', selected.size)" @close="bulkRoute = false">
      <RouteEditor :names="[...selected]" @saved="bulkRoute = false; selected.clear()" @cancel="bulkRoute = false" />
    </Modal>
  </div>
</template>

<style>
.search { position: relative; display: flex; align-items: center; flex: 1; min-width: 180px; max-width: 360px; }
.search svg { position: absolute; left: 11px; color: var(--muted); }
.search .input { width: 100%; padding-left: 34px; }
</style>
