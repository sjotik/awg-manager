<script setup>
// Новый клиент: имя, при желании IP/DNS/keepalive и маршрут; после создания сразу QR
import { reactive, ref, computed } from 'vue'
import { t } from '../i18n.js'
import { api, session } from '../api.js'
import { outbounds, routeSupported, routeChoices, refresh } from '../store.js'
import { attempt, useDirtyGuard, confirmLeave } from '../ui.js'
import Modal from './Modal.vue'

const emit = defineEmits(['close', 'created'])
const NAME = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,31}$/
// каскад выключен — новый клиент выходит напрямую (явно: при включении каскада его маршрут не поменяется сам)
const f = reactive({ name: '', ip: '', dns: '', keepalive: '', mode: routeChoices.value.cascade ? 'cascade' : 'direct',
  outbound: outbounds.value[0]?.name || '', fallback: 'blocked' })
const more = ref(false)
const busy = ref(false)
const err = ref('')
const DNS = /^\s*\d{1,3}(\.\d{1,3}){3}(\s*,\s*\d{1,3}(\.\d{1,3}){3})*\s*$/
const valid = computed(() => NAME.test(f.name) && (f.keepalive === '' || (/^\d+$/.test(f.keepalive) && +f.keepalive <= 65535))
  && (f.dns === '' || DNS.test(f.dns)))

async function save() {
  if (!valid.value) return false
  busy.value = true
  err.value = ''
  const body = { name: f.name, ip: f.ip || null, dns: f.dns || null, keepalive: f.keepalive === '' ? null : +f.keepalive }
  if (session.cascade && routeSupported.value) Object.assign(body, { route: f.mode, outbound: f.mode === 'outbound' ? f.outbound : null, fallback: f.mode === 'outbound' ? f.fallback : null })
  const r = await attempt(() => api('clients', { method: 'POST', body }), t('done'))
  busy.value = false
  if (!r) return false
  f.name = ''
  refresh()
  emit('created', r)
  return true
}
const dirty = () => !!(f.name || f.ip || f.dns || f.keepalive)
useDirtyGuard({ dirty, save, reset: () => Object.assign(f, { name: '', ip: '', dns: '', keepalive: '' }) })
async function close() { if (await confirmLeave()) emit('close') }
</script>

<template>
  <Modal :title="t('addClient')" @close="close">
    <form @submit.prevent="save">
      <div class="field">
        <label for="cn">{{ t('name') }}</label>
        <input id="cn" v-model.trim="f.name" class="input" maxlength="32" autofocus autocomplete="off" :placeholder="t('namePh')"
               :class="{ invalid: f.name && !NAME.test(f.name) }" />
        <span class="hint">{{ t('nameRule') }}</span>
      </div>
      <template v-if="session.cascade && routeSupported">
        <div class="field">
          <label>{{ t('route') }}</label>
          <div class="seg">
            <button v-for="m in ['cascade', 'direct', 'outbound']" :key="m" type="button" :class="{ on: f.mode === m }" :disabled="!routeChoices[m]"
                    :title="routeChoices[m] ? '' : t('routeOff.' + m)" @click="f.mode = m">{{ t('routeMode.' + m) }}</button>
          </div>
          <span v-if="!routeChoices.cascade || !routeChoices.outbound" class="hint">
            <template v-if="!routeChoices.cascade">{{ t('routeOff.cascade') }}. </template><template v-if="!routeChoices.outbound">{{ t('routeOff.outbound') }}.</template>
          </span>
          <span v-if="f.mode === 'direct' && routeChoices.cascade" class="hint c-warn">⚠ {{ t('directWarn') }}</span>
        </div>
        <div v-if="f.mode === 'outbound'" class="field">
          <select v-model="f.outbound" class="input"><option v-for="o in outbounds" :key="o.name" :value="o.name">{{ o.name }}</option></select>
          <label>{{ t('fallback') }}</label>
          <div class="seg"><button v-for="x in ['blocked', 'cascade', 'direct']" :key="x" type="button" :class="{ on: f.fallback === x }" @click="f.fallback = x">{{ t('fb.' + x) }}</button></div>
        </div>
      </template>
      <button type="button" class="btn ghost sm" @click="more = !more">{{ t('advanced') }} {{ more ? '▴' : '▾' }}</button>
      <div v-if="more" class="adv">
        <div class="field"><label>{{ t('ipAuto') }}</label><input v-model.trim="f.ip" class="input mono" placeholder="10.66.66.42" /></div>
        <div class="field"><label>{{ t('dnsDefault') }}</label><input v-model.trim="f.dns" class="input mono" placeholder="1.1.1.1, 8.8.8.8" :class="{ invalid: f.dns && !DNS.test(f.dns) }" />
          <span class="hint">{{ t('dnsHint') }}</span></div>
        <div class="field"><label>{{ t('keepalive') }}</label><input v-model.trim="f.keepalive" class="input mono" inputmode="numeric" placeholder="25" /></div>
      </div>
      <p v-if="err" class="error-text">{{ err }}</p>
    </form>
    <template #foot>
      <button class="btn" @click="close">{{ t('cancel') }}</button>
      <button class="btn primary" :class="{ busy }" :disabled="busy || !valid" @click="save">{{ t('save') }}</button>
    </template>
  </Modal>
</template>

<style>
.adv { margin-top: 12px; }
</style>
