<script setup>
// Карточка клиента (drawer в A, окно в B): подключение (QR, конфиг), маршрут, трафик, сведения и действия
import { computed, ref, watch } from 'vue'
import { t, bytes, ago } from '../i18n.js'
import { api, fileUrl, session } from '../api.js'
import { routeSupported, refresh, selfClient } from '../store.js'
import { ask, attempt, notify, confirmLeave } from '../ui.js'
import Modal from './Modal.vue'
import Icon from './Icon.vue'
import RouteBadge from './RouteBadge.vue'
import RouteEditor from './RouteEditor.vue'

const props = defineProps({ client: Object, asModal: Boolean, initialConfig: String })
const emit = defineEmits(['close', 'renamed'])

const tab = ref('connect')
const config = ref(props.initialConfig || null)
const qr = ref(null)
const stats = ref(null)
const renameTo = ref('')
const busy = ref('')
const editor = ref(null)
const name = computed(() => props.client.name)
const isSelf = computed(() => selfClient.value === name.value)

async function loadConfig() {
  if (config.value) { qr.value = fileUrl(`clients/${name.value}/qr.svg`, { t: Date.now() }); return }
  try {
    const r = await api(`clients/${name.value}/config`)
    config.value = r.config
    qr.value = r.config ? fileUrl(`clients/${name.value}/qr.svg`, { t: Date.now() }) : null
  } catch (e) { config.value = '' }
}
watch(name, () => { config.value = null; stats.value = null; loadConfig() }, { immediate: true })
watch(tab, async (v) => {
  if (v === 'traffic' && !stats.value) {
    try { stats.value = (await api(`clients/${name.value}/stats`)).clients?.[0] || { downloaded_bytes: 0, uploaded_bytes: 0, total_bytes: 0 } } catch { stats.value = null }
  }
  if (v === 'info') renameTo.value = name.value
})

async function copy() { await navigator.clipboard.writeText(config.value); notify(t('copied')) }
async function remove() {
  const ok = await ask(t('removeQ', name.value), { danger: true, word: isSelf.value ? name.value : '', warn: isSelf.value ? t('selfWarn') : '' })
  if (!ok) return
  busy.value = 'remove'
  const r = await attempt(() => api(`clients/${name.value}`, { method: 'DELETE' }), t('done'))
  busy.value = ''
  if (r) { refresh(); emit('close', true) }
}
async function reissue() {
  const ok = await ask(t('reissueQ', name.value), { danger: true, word: isSelf.value ? name.value : '', warn: isSelf.value ? t('selfWarn') : '' })
  if (!ok) return
  busy.value = 'reissue'
  const r = await attempt(() => api(`clients/${name.value}/reissue`, { method: 'POST' }), t('done'))
  busy.value = ''
  if (r) { config.value = null; await loadConfig(); tab.value = 'connect'; refresh() }
}
async function rename() {
  busy.value = 'rename'
  const r = await attempt(() => api(`clients/${name.value}/rename`, { method: 'POST', body: { new: renameTo.value } }), t('done'))
  busy.value = ''
  if (r) { refresh(); emit('renamed', renameTo.value) }
}
async function close() { if (await confirmLeave()) emit('close') }
const NAME = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,31}$/
</script>

<template>
  <Modal :drawer="!asModal" :wide="asModal" :title="client.name" @close="close">
    <template #head>
      <span class="dot" :class="{ ok: client.hs === 'online', ring: client.hs === 'never' }"></span>
      <div class="grow">
        <h2 class="ellipsis panel-title">{{ client.name }}</h2>
        <div class="muted small">{{ t('hs.' + client.hs) }}<template v-if="client.latest_handshake"> · {{ ago(client.latest_handshake) }}</template></div>
      </div>
      <RouteBadge v-if="session.cascade" :route="client.route" />
    </template>

    <div class="tabs" role="tablist">
      <button v-for="k in ['connect', ...(session.cascade ? ['route'] : []), 'traffic', 'info']" :key="k" role="tab"
              :class="{ on: tab === k }" :aria-selected="tab === k" @click="tab = k">{{ t('tabs.' + k) }}</button>
    </div>

    <section v-if="tab === 'connect'">
      <div v-if="config" class="qr">
        <img v-if="qr" :src="qr" alt="QR" @error="qr = null" />
        <pre class="mono">{{ config }}</pre>
      </div>
      <p v-else-if="config === ''" class="muted">{{ t('imported') }}</p>
      <div v-if="config" class="row panel-actions">
        <button class="btn" @click="copy"><Icon name="copy" :size="16" />{{ t('copy') }}</button>
        <a class="btn" :href="fileUrl(`clients/${client.name}/conf`)"><Icon name="download" :size="16" />{{ t('download') }}</a>
      </div>
    </section>

    <section v-else-if="tab === 'route'">
      <RouteEditor v-if="routeSupported" ref="editor" :names="[client.name]" :current="client.route" inline />
      <p v-else class="muted">{{ t('routeSoon') }}</p>
    </section>

    <section v-else-if="tab === 'traffic'">
      <div class="grid kpis two">
        <div class="card kpi"><div class="label">{{ t('down') }} · {{ t('thisMonth') }}</div><div class="value">{{ bytes(stats?.downloaded_bytes ?? null) }}</div></div>
        <div class="card kpi"><div class="label">{{ t('up') }} · {{ t('thisMonth') }}</div><div class="value">{{ bytes(stats?.uploaded_bytes ?? null) }}</div></div>
      </div>
      <p class="muted small">{{ t('down') }} / {{ t('up') }} ({{ t('lastSeen').toLowerCase() }}): {{ bytes(client.tx_bytes) }} / {{ bytes(client.rx_bytes) }}</p>
    </section>

    <section v-else-if="tab === 'info'">
      <dl class="facts">
        <dt>{{ t('ip') }}</dt><dd class="mono">{{ client.ips.join(', ') }}</dd>
        <dt>{{ t('created') }}</dt><dd>{{ client.created }}</dd>
        <dt>Endpoint</dt><dd class="mono">{{ client.endpoint || '—' }}</dd>
      </dl>
      <div class="field">
        <label>{{ t('newName') }}</label>
        <div class="row nowrap">
          <input v-model="renameTo" class="input grow" maxlength="32" :class="{ invalid: renameTo && !NAME.test(renameTo) }" />
          <button class="btn" :class="{ busy: busy === 'rename' }" :disabled="!NAME.test(renameTo) || renameTo === client.name || !!busy" @click="rename">{{ t('rename') }}</button>
        </div>
        <span class="hint">{{ t('nameRule') }}</span>
      </div>
      <div class="row panel-actions">
        <button class="btn" :class="{ busy: busy === 'reissue' }" :disabled="!!busy" @click="reissue"><Icon name="key" :size="16" />{{ t('reissue') }}</button>
        <button class="btn danger" :class="{ busy: busy === 'remove' }" :disabled="!!busy" @click="remove"><Icon name="trash" :size="16" />{{ t('remove') }}</button>
      </div>
    </section>

    <template v-if="asModal" #foot><button class="btn" @click="close">{{ t('close') }}</button></template>
  </Modal>
</template>

<style>
.panel-title { margin: 0; font-size: 17px; }
.panel-actions { margin-top: 14px; }
.facts { display: grid; grid-template-columns: max-content 1fr; gap: 6px 16px; margin: 0 0 18px; }
.facts dt { color: var(--muted); }
.facts dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.kpis.two { grid-template-columns: 1fr 1fr; margin-bottom: 12px; }
</style>
