<script setup>
// Server → State: check for a new version and install from the release (the server verifies signature and sums)
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { t, ago } from '../i18n.js'
import { api } from '../api.js'
import { ask, attempt, notify } from '../ui.js'
import { upd, loadUpdate } from '../update.js'
import Icon from './Icon.vue'
import { INSTALL_TIMEOUT_MS, POLL_INSTALL_MS, RELOAD_DELAY_MS } from '../limits.js'

const info = computed(() => upd.info)
const busy = ref('')
onMounted(() => { loadUpdate(); if (upd.waiting || info.value?.installing) watchInstall() })
let timer = null
onUnmounted(() => clearInterval(timer))

async function check() {
  busy.value = 'check'
  const r = await attempt(() => api('update/check', { method: 'POST', body: {} }))
  busy.value = ''
  if (r) { upd.info = r.update || upd.info; if (!upd.info?.newer) notify(t('updLatest', upd.info?.current)) }
}

async function install() {
  if (!await ask(t('updInstallQ', info.value.latest), { warn: t('updInstallWarn') })) return
  busy.value = 'install'
  const r = await attempt(() => api('update/install', { method: 'POST', body: {}, timeout: INSTALL_TIMEOUT_MS }))
  busy.value = ''
  if (r) { upd.waiting = info.value.latest; watchInstall() }
}

// the panel restarts during install: wait until it answers with the new version, then reload the page
function watchInstall() {
  clearInterval(timer)
  const target = upd.waiting
  timer = setInterval(async () => {
    const i = await loadUpdate()
    if (!i) return
    if (target && i.current === target) { clearInterval(timer); upd.waiting = false; notify(t('updDone', target)); setTimeout(() => location.reload(), RELOAD_DELAY_MS) }
    else if (!i.installing && i.install?.result === 'failed') { clearInterval(timer); upd.waiting = false; notify(t('updFailed', i.install.log || ''), true) }
  }, POLL_INSTALL_MS)
}
</script>

<template>
  <div class="card upd">
    <div class="row between wrap">
      <h2 class="m0">{{ t('updTitle') }}</h2>
      <button class="btn" :class="{ busy: busy === 'check' }" :disabled="!!busy || !!upd.waiting" @click="check"><Icon name="restart" :size="16" />{{ t('updCheck') }}</button>
    </div>
    <p v-if="upd.waiting || info?.installing" class="upd-line"><span class="spinner" /> {{ t('updInstalling', upd.waiting || info?.install?.version || '') }}</p>
    <template v-else-if="info">
      <div v-if="info.newer" class="upd-new">
        <div><b>{{ t('updAvailable', info.latest) }}</b> <span class="muted">· {{ t('updInstalled', info.current) }}</span>
          · <a :href="info.url" target="_blank" rel="noopener">{{ t('updNotes') }}</a></div>
        <button class="btn primary" :class="{ busy: busy === 'install' }" :disabled="!!busy || info.signed === false" @click="install"><Icon name="download" :size="16" />{{ t('updInstall') }}</button>
      </div>
      <p v-if="info.newer && info.signed === false" class="hint">{{ t('updUnsigned') }}</p>
      <p v-else-if="!info.newer && info.checked" class="muted upd-line">{{ t('updLatest', info.current) }}</p>
      <p v-if="info.install?.result === 'failed'" class="error">{{ t('updFailed', info.install.log || '') }}</p>
      <p class="hint">{{ info.checked ? t('updChecked', ago(info.checked)) : t('updNever') }}</p>
    </template>
  </div>
</template>

<style>
.upd .upd-new { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-top: 12px; padding: 12px 14px; border-radius: 12px;
  background: color-mix(in srgb, var(--accent) 10%, transparent); border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent); }
.upd .upd-line { display: flex; align-items: center; gap: 8px; margin: 12px 0 0; }
.upd .spinner { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent); animation: updspin .8s linear infinite; }
@keyframes updspin { to { transform: rotate(360deg) } }
</style>
