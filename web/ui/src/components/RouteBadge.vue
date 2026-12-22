<script setup>
// Маршрут клиента одной пилюлей: что действует сейчас; если сработал резерв — с пометкой
import { computed } from 'vue'
import { t } from '../i18n.js'

const props = defineProps({ route: Object })
const view = computed(() => {
  const r = props.route, e = r.effective
  const fb = e.reason === 'fallback' || e.reason === 'outbound_dead' || e.reason === 'outbound_missing'
  if (e.target === 'blocked') return { cls: 'bad', text: '⊘ ' + t('t.blocked'), fb }
  if (e.target === 'direct') return { cls: e.reason === 'cascade_off' ? '' : 'warn', text: t('routeMode.direct'), fb }
  if (e.target === 'outbound') return { cls: 'pin', text: '→ ' + e.outbound, fb }
  return { cls: 'accent', text: t('routeMode.cascade'), fb }
})
</script>

<template>
  <span class="pill" :class="view.cls" :title="route.mode === 'outbound' ? `${t('routeMode.outbound')}: ${route.outbound}` : ''">
    {{ view.text }}<template v-if="view.fb"> · {{ t('fallback').toLowerCase() }}</template>
  </span>
</template>
