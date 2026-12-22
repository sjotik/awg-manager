<script setup>
// Monthly traffic: totals, per-client bars, month paging, Collect now
import { computed, onUnmounted, ref, watch } from 'vue'
import { t, bytes, prefs } from '../i18n.js'
import { api } from '../api.js'
import { route, setQuery, go } from '../router.js'
import { attempt } from '../ui.js'
import Icon from '../components/Icon.vue'
import { TRAFFIC_REFRESH_MS } from '../limits.js'

// month by the browser clock (the server uses its own time zone for month bounds)
const now = new Date()
const cur = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
const month = computed(() => (/^\d{4}-\d{2}$/.test(route.query.month || '') ? route.query.month : cur))
const data = ref(null)
const busy = ref(false)
async function load() {
  const m = month.value
  const r = await attempt(() => api('stats', { params: { month: m } }))
  if (m === month.value) data.value = r          // the month changed meanwhile
}
watch(month, load, { immediate: true })
// current month is live (snapshot + counter delta): refresh while the page is open
const timer = setInterval(() => { if (month.value === cur && !document.hidden) load() }, TRAFFIC_REFRESH_MS)
onUnmounted(() => clearInterval(timer))

function shift(d) {
  const [y, m] = month.value.split('-').map(Number)
  const x = new Date(Date.UTC(y, m - 1 + d, 1)).toISOString().slice(0, 7)
  if (x <= cur) setQuery({ month: x })
}
// explicit period: "1 – 22 December" for the current month (up to today), "1 – 30 November" for past ones
const range = computed(() => {
  const [y, m] = month.value.split('-').map(Number)
  const last = month.value === cur ? now.getDate() : new Date(y, m, 0).getDate()
  const f = new Intl.DateTimeFormat(prefs.lang, { day: 'numeric', month: 'long' })
  return `${f.format(new Date(y, m - 1, 1))} – ${f.format(new Date(y, m - 1, last))}`
})
const label = computed(() => {
  const [y, m] = month.value.split('-').map(Number)
  return new Intl.DateTimeFormat(prefs.lang, { month: 'long', year: 'numeric' }).format(new Date(Date.UTC(y, m - 1, 15)))
})
async function collect() {
  busy.value = true
  await attempt(() => api('collect', { method: 'POST' }), t('done'))
  busy.value = false
  load()
}
const max = computed(() => Math.max(1, ...(data.value?.clients || []).map((c) => c.total_bytes)))
</script>

<template>
  <div class="stack">
    <div class="page-head">
      <div class="row">
        <button class="btn icon" :aria-label="'prev'" @click="shift(-1)"><Icon name="back" /></button>
        <div class="month"><h2 class="m0">{{ label }}</h2>
          <div class="small muted">{{ range }}<template v-if="month === cur"> · {{ t('liveData') }}</template></div></div>
        <button class="btn icon" :aria-label="'next'" :disabled="month >= cur" @click="shift(1)"><Icon name="chevron" /></button>
      </div>
      <button class="btn" :class="{ busy }" :disabled="busy" @click="collect"><Icon name="restart" :size="16" />{{ t('collectNow') }}</button>
    </div>
    <template v-if="data">
      <div class="grid kpis three">
        <div class="card kpi"><div class="label">{{ t('down') }}</div><div class="value">{{ bytes(data.total.downloaded_bytes) }}</div></div>
        <div class="card kpi"><div class="label">{{ t('up') }}</div><div class="value">{{ bytes(data.total.uploaded_bytes) }}</div></div>
        <div class="card kpi"><div class="label">{{ t('total') }}</div><div class="value">{{ bytes(data.total.total_bytes) }}</div></div>
      </div>
      <section class="card flush">
        <div class="card-head"><h2>{{ t('perClient') }}</h2></div>
        <div v-if="data.clients.length" class="table-wrap">
          <table class="t">
            <thead><tr><th>{{ t('name') }}</th><th class="hide-sm w40"></th><th class="num">{{ t('down') }}</th><th class="num hide-sm">{{ t('up') }}</th><th class="num">{{ t('total') }}</th></tr></thead>
            <tbody>
              <tr v-for="c in data.clients" :key="c.public_key" @click="!c.removed && go('/clients/' + encodeURIComponent(c.name))">
                <td><b>{{ c.name }}</b> <span v-if="c.removed" class="pill">{{ t('removed') }}</span></td>
                <td class="hide-sm"><div class="bar"><i :style="{ width: (100 * c.total_bytes) / max + '%' }"></i></div></td>
                <td class="num">{{ bytes(c.downloaded_bytes) }}</td>
                <td class="num hide-sm">{{ bytes(c.uploaded_bytes) }}</td>
                <td class="num"><b>{{ bytes(c.total_bytes) }}</b></td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty">{{ t('noData') }}</div>
      </section>
    </template>
  </div>
</template>

<style>
.month { min-width: 160px; text-align: center; }
.month h2 { text-transform: capitalize; }
.kpis.three { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.w40 { width: 40%; }
@media (max-width: 639px) { .kpis.three { grid-template-columns: 1fr; } }
</style>
