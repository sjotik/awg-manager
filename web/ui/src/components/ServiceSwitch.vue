<script setup>
// Переключатель сервисов в боковом меню: AmneziaWG / WireGuard (только настроенные); второго нет — ссылка «добавить»
import { computed } from 'vue'
import { t } from '../i18n.js'
import { session, configured } from '../api.js'
import { switchService } from '../store.js'
import { href, route, go } from '../router.js'
// карточка клиента или outbound'а другого сервиса не остаётся открытой; раздел «Сервер → …» сохраняется
function pick(id) {
  switchService(id)
  if (route.parts.length > 1 && route.parts[0] !== 'server') go('/' + route.parts[0])
}

const list = computed(() => configured())
const canAdd = computed(() => session.services.some((x) => !x.configured))
</script>

<template>
  <div v-if="list.length > 1" class="svc-switch seg" role="tablist" :aria-label="t('svc.switch')">
    <button v-for="s in list" :key="s.id" role="tab" :aria-selected="session.svc === s.id" :class="{ on: session.svc === s.id }"
            :title="s.package" @click="session.svc !== s.id && pick(s.id)">
      <span class="dot" :class="s.active ? 'ok' : 'bad'" />{{ s.title }}
    </button>
  </div>
  <a v-else-if="list.length === 1 && canAdd" class="svc-add small" :href="href('/server/services')">+ {{ t('svc.addOther') }}</a>
</template>

<style>
.svc-switch.seg { display: flex; flex-wrap: nowrap; gap: 2px; margin: 4px 0 10px; padding: 3px; border-radius: 10px; background: var(--line); }
.svc-switch.seg button { flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-width: 0; padding: 6px 4px; border: 0; border-radius: 8px;
  background: transparent; color: var(--muted); font: inherit; font-size: 12px; cursor: pointer; white-space: nowrap; }
.svc-switch.seg button.on { background: var(--card); color: var(--text); box-shadow: 0 1px 3px rgb(0 0 0 / .12); }
.svc-switch .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); }
.svc-switch .dot.ok { background: var(--ok, #22c55e); }
.svc-switch .dot.bad { background: var(--bad, #ef4444); }
.svc-add { display: block; margin: 0 0 10px; color: var(--muted); }
.svc-add:hover { color: var(--accent); }
</style>
