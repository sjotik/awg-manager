<script setup>
import { limits, portOk } from '../limits.js'
const trialD = () => t('minutes', Math.round(limits.trial_seconds / 60))
// Сервер → Доступ к панели: режим и порт (пробная смена с откатом) и список IP, с которых панель открывается
import { computed, onMounted, ref, watch } from 'vue'
import { t } from '../i18n.js'
import { api } from '../api.js'
import { ask, attempt } from '../ui.js'
import { access, loadAccess } from '../access.js'
import Icon from './Icon.vue'
import Help from './Help.vue'

const info = computed(() => access.info)
onMounted(loadAccess)

// ----- режим и порт -----
const mode = ref('public')
const port = ref('')
watch(info, (v) => { if (v) { mode.value = v.mode === 'local' ? 'local' : 'public'; port.value = String(v.port || '') } }, { immediate: true })
const portErr = computed(() => (portOk(port.value) ? '' : t('accessPortBad', limits.port_min, limits.port_max)))
const modeChanged = computed(() => info.value && (mode.value !== info.value.mode || port.value !== String(info.value.port)))
const switched = ref(null)                 // { url, until } после пробной смены
const busy = ref('')
async function applyMode() {
  if (portErr.value || !modeChanged.value) return
  const local = mode.value === 'local'
  const ok = await ask(t(local ? 'accessToLocalQ' : 'accessToPublicQ', port.value, trialD()), local ? { danger: true, word: 'local', warn: t('accessLocalWarn', port.value, trialD()) } : {})
  if (!ok) return
  busy.value = 'mode'
  const r = await attempt(() => api('access/mode', { method: 'POST', body: { mode: mode.value, port: +port.value } }).catch((e) => {
    if (e.key === 'bad_value') e.message = t('accessPortBad', limits.port_min, limits.port_max)
    throw e
  }))
  busy.value = ''
  if (r) { switched.value = { url: r.web?.url || '', until: r.trial_until }; loadAccess() }
}

// ----- список IP -----
const allow = ref([])
const allowNew = ref('')
watch(info, (v) => { if (v) allow.value = [...v.allow] }, { immediate: true })
const NET = /^(\d{1,3}(\.\d{1,3}){3}(\/\d{1,2})?|[0-9a-fA-F:]{2,39}(\/\d{1,3})?)$/
const allowErr = computed(() => (allowNew.value.trim() && !NET.test(allowNew.value.trim()) ? t('allowBad') : ''))
const allowChanged = computed(() => info.value && allow.value.join(',') !== info.value.allow.join(','))
const meCovered = computed(() => !allow.value.length || allow.value.some((n) => covers(n, info.value?.client_ip || '')))
function covers(net, ip) {                 // только IPv4 подсети проверяем здесь; точный ответ даст сервер
  const [base, bits = ip.includes(':') ? '128' : '32'] = net.split('/')
  if (ip.includes(':') || base.includes(':')) return base.toLowerCase() === ip.toLowerCase() || bits === '0'
  const n = (s) => s.split('.').reduce((a, x) => (a << 8) + +x, 0) >>> 0
  const m = +bits === 0 ? 0 : (~0 << (32 - +bits)) >>> 0
  return ((n(base) & m) >>> 0) === ((n(ip) & m) >>> 0)
}
function addAllow(v = allowNew.value.trim()) {
  if (!v || !NET.test(v) || allow.value.includes(v)) return
  allow.value.push(v); allowNew.value = ''
}
async function saveAllow() {
  busy.value = 'allow'
  const r = await attempt(() => api('access/allow', { method: 'POST', body: { allow: allow.value } }).catch((e) => {
    if (e.key === 'allow_locks_you_out') e.message = t('allowLocksYou', info.value.client_ip)
    else if (e.key === 'web_bad_allow') e.message = `${t('allowBad')}: ${e.data.message}`
    throw e
  }), t('done'))
  busy.value = ''
  if (r) loadAccess()
}
</script>

<template>
  <div v-if="info" class="access">
    <h3>{{ t('accessModeTitle') }} <Help :text="t('accessModeHelp', trialD())" /></h3>
    <div class="row wrap access-row">
      <div class="seg">
        <button type="button" :class="{ on: mode === 'local' }" @click="mode = 'local'">{{ t('accessLocal') }}</button>
        <button type="button" :class="{ on: mode === 'public' }" @click="mode = 'public'">{{ t('accessPublic') }}</button>
      </div>
      <label class="row nowrap port-field">{{ t('port') }}
        <input v-model.trim="port" class="input mono" inputmode="numeric" maxlength="5" :class="{ invalid: portErr }" />
      </label>
      <button class="btn primary" :class="{ busy: busy === 'mode' }" :disabled="!modeChanged || !!portErr || !!busy" @click="applyMode">{{ t('apply') }}</button>
    </div>
    <span v-if="portErr" class="error">{{ portErr }}</span>
    <p class="hint">{{ t(mode === 'local' ? 'accessLocalHint' : 'accessPublicHint', port || '…') }}</p>
    <div v-if="switched" class="switched">
      <Icon name="alert" :size="16" />
      <span>{{ t('accessSwitched', trialD()) }} <a v-if="switched.url" :href="switched.url" target="_blank" rel="noopener" class="mono">{{ switched.url }}</a></span>
    </div>

    <h3>{{ t('allowTitle') }} <Help :text="t('allowHelp')" /></h3>
    <p class="hint">{{ info.allow.length ? t('allowOnly') : t('allowAny') }} · {{ t('allowYou', info.client_ip) }}
      <a v-if="!allow.some((n) => covers(n, info.client_ip))" href="#" @click.prevent="addAllow(info.client_ip)">{{ t('allowAddMe') }}</a></p>
    <div class="row nowrap probe-add">
      <input v-model="allowNew" class="input mono grow" :placeholder="t('allowPlaceholder')" :class="{ invalid: allowErr }" @keydown.enter.prevent="addAllow()" />
      <button type="button" class="btn icon" :aria-label="t('probeAdd')" :data-tip="t('probeAdd')" :disabled="!allowNew.trim() || !!allowErr" @click="addAllow()"><Icon name="plus" :size="18" /></button>
    </div>
    <span v-if="allowErr" class="error">{{ allowErr }}</span>
    <div v-if="allow.length" class="tags">
      <span v-for="n in allow" :key="n" class="tag mono">{{ n }}
        <button type="button" :aria-label="t('probeRemove', n)" @click="allow = allow.filter((x) => x !== n)"><Icon name="x" :size="12" /></button></span>
    </div>
    <span v-if="!meCovered" class="error">{{ t('allowLocksYou', info.client_ip) }}</span>
    <div class="row">
      <button class="btn primary" :class="{ busy: busy === 'allow' }" :disabled="!allowChanged || !meCovered || !!busy" @click="saveAllow">{{ t('save') }}</button>
      <button v-if="allowChanged" class="btn" @click="allow = [...info.allow]">{{ t('cancel') }}</button>
    </div>
  </div>
</template>

<style>
.access { display: flex; flex-direction: column; gap: 8px; max-width: 640px; margin-bottom: 18px; }
.access h3 { display: flex; align-items: center; gap: 6px; margin: 14px 0 2px; }
.access-row { gap: 10px; align-items: center; }
.port-field { gap: 8px; color: var(--muted); }
.port-field .input { width: 96px; }
.access .switched { display: flex; gap: 8px; align-items: flex-start; padding: 10px 12px; border-radius: 10px;
  background: color-mix(in srgb, var(--warn) 12%, transparent); border: 1px solid color-mix(in srgb, var(--warn) 40%, transparent); }
.access .switched a { word-break: break-all; }
</style>
