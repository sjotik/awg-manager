<script setup>
// Root: session, login, shell, snapshot polling
import { onMounted, onUnmounted, watch } from 'vue'
import { session, loadSession } from './api.js'
import { refresh, refreshStats } from './store.js'
import Overlays from './components/Overlays.vue'
import Background from './components/Background.vue'
import Login from './views/Login.vue'
import Shell from './shells/Shell.vue'
import AccessTrial from './components/AccessTrial.vue'
import { SNAPSHOT_POLL_MS } from './limits.js'


let timer = null
function poll() { if (!document.hidden && session.authed) refresh() }
function vis() { if (!document.hidden && session.authed) { refresh(); refreshStats() } }

onMounted(async () => {
  try { await loadSession() } catch { session.ready = true }
  timer = setInterval(poll, SNAPSHOT_POLL_MS)
  document.addEventListener('visibilitychange', vis)
})
onUnmounted(() => { clearInterval(timer); document.removeEventListener('visibilitychange', vis) })
watch(() => session.authed, (a) => { if (a) { refresh(); refreshStats(true) } })
</script>

<template>
  <Background :stars="session.ready && !session.authed" />
  <template v-if="session.ready">
    <Login v-if="!session.authed" />
    <Shell v-else />
    <AccessTrial v-if="session.authed" />
  </template>
  <Overlays />
</template>
