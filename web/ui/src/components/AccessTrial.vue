<script setup>
// Trial access banner: the new mode/port stay only if confirmed, otherwise the timer rolls back
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { t } from '../i18n.js'
import { api } from '../api.js'
import { attempt } from '../ui.js'
import { access, loadAccess, serverNow } from '../access.js'
import { CLOCK_TICK_MS } from '../limits.js'

const now = ref(serverNow())
let timer = null
onMounted(() => { loadAccess(); timer = setInterval(() => { now.value = serverNow() }, CLOCK_TICK_MS) })
onUnmounted(() => clearInterval(timer))
const left = computed(() => (access.info?.trial_until ? access.info.trial_until - now.value : 0))
const busy = ref(false)
async function confirm() {
  busy.value = true
  const r = await attempt(() => api('access/confirm', { method: 'POST', body: {} }), t('accessConfirmed'))
  busy.value = false
  if (r) loadAccess()
}
</script>

<template>
  <div v-if="left > 0" class="trial-banner glass" role="alert">
    <span>{{ t('accessTrial', left) }}</span>
    <button class="btn primary sm" :class="{ busy }" :disabled="busy" @click="confirm">{{ t('accessConfirm') }}</button>
  </div>
</template>

<style>
.trial-banner { position: fixed; left: 50%; bottom: 20px; transform: translateX(-50%); z-index: 60; display: flex; align-items: center; gap: 14px;
  padding: 12px 16px; border-radius: 14px; border: 1px solid color-mix(in srgb, var(--warn) 55%, transparent);
  background: color-mix(in srgb, var(--warn) 14%, var(--solid)); box-shadow: var(--shadow); max-width: calc(100vw - 32px); }
</style>
