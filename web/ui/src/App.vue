<script setup>
// Корень: сессия, вход, выбор оболочки (A по умолчанию, B — ?ui=b на стенде), опрос снимка
import { defineAsyncComponent, onMounted, onUnmounted, watch } from 'vue'
import { session, loadSession } from './api.js'
import { refresh, refreshStats } from './store.js'
import Overlays from './components/Overlays.vue'
import Background from './components/Background.vue'
import Login from './views/Login.vue'
import ShellA from './shells/ShellA.vue'
import AccessTrial from './components/AccessTrial.vue'

const ShellB = defineAsyncComponent(() => import('./shells/ShellB.vue'))
const variant = new URLSearchParams(location.search).get('ui') === 'b' ? 'b' : 'a'
document.documentElement.classList.toggle('ui-b', variant === 'b')

let timer = null
function poll() { if (!document.hidden && session.authed) refresh() }
function vis() { if (!document.hidden && session.authed) { refresh(); refreshStats() } }

onMounted(async () => {
  try { await loadSession() } catch { session.ready = true }
  timer = setInterval(poll, 5000)
  document.addEventListener('visibilitychange', vis)
})
onUnmounted(() => { clearInterval(timer); document.removeEventListener('visibilitychange', vis) })
watch(() => session.authed, (a) => { if (a) { refresh(); refreshStats(true) } })
</script>

<template>
  <Background :stars="session.ready && !session.authed" />
  <template v-if="session.ready">
    <Login v-if="!session.authed" />
    <ShellB v-else-if="variant === 'b'" />
    <ShellA v-else />
    <AccessTrial v-if="session.authed" />
  </template>
  <Overlays />
</template>
