<script setup>
// Client table: column sorting, checkbox selection
import { computed } from 'vue'
import { t, bytes, ago } from '../i18n.js'
import { session } from '../api.js'
import { route, setQuery } from '../router.js'
import RouteBadge from './RouteBadge.vue'
import Icon from './Icon.vue'

const props = defineProps({ rows: Array, selected: Set })
const emit = defineEmits(['open', 'toggle', 'toggleAll', 'qr', 'copy', 'remove'])

const sortKey = computed(() => route.query.sort || 'seen')
const desc = computed(() => route.query.dir !== 'asc')
const val = {
  name: (c) => c.name.toLowerCase(), ip: (c) => c.ip.split('.').map((x) => x.padStart(3, '0')).join('.'),
  seen: (c) => c.latest_handshake || 0, down: (c) => c.tx_bytes || 0,
  up: (c) => c.rx_bytes || 0, route: (c) => c.route.effective.target + (c.route.effective.outbound || ''),
}
const sorted = computed(() => {
  const f = val[sortKey.value] || val.seen
  return [...props.rows].sort((a, b) => {
    const x = f(a), y = f(b)
    return (x < y ? -1 : x > y ? 1 : 0) * (desc.value ? -1 : 1)
  })
})
function sort(k) {
  setQuery({ sort: k, dir: sortKey.value === k && desc.value ? 'asc' : (k === 'name' || k === 'ip' || k === 'route') && sortKey.value !== k ? 'asc' : 'desc' })
}
const arrow = (k) => (sortKey.value === k ? (desc.value ? ' ↓' : ' ↑') : '')
const allOn = computed(() => props.rows.length > 0 && props.rows.every((c) => props.selected.has(c.name)))
</script>

<template>
  <div class="table-wrap">
    <table class="t">
      <thead>
        <tr>
          <th class="w-check"><input type="checkbox" class="check" :checked="allOn" :aria-label="'all'" @change="emit('toggleAll', !allOn)" /></th>
          <th class="sortable" @click="sort('name')">{{ t('name') }}{{ arrow('name') }}</th>
          <th class="sortable hide-sm" @click="sort('ip')">{{ t('ip') }}{{ arrow('ip') }}</th>
          <th class="sortable" @click="sort('seen')">{{ t('lastSeen') }}{{ arrow('seen') }}</th>
          <th v-if="session.cascade" class="sortable hide-sm" @click="sort('route')">{{ t('route') }}{{ arrow('route') }}</th>
          <th class="sortable num hide-sm" @click="sort('down')">{{ t('down') }}{{ arrow('down') }}</th>
          <th class="sortable num hide-sm hide-md" @click="sort('up')">{{ t('up') }}{{ arrow('up') }}</th>
          <th class="w-actions"></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="c in sorted" :key="c.name" :class="{ selected: selected.has(c.name) }" @click="emit('open', c)">
          <td class="w-check" @click.stop><input type="checkbox" class="check" :checked="selected.has(c.name)" :aria-label="c.name" @change="emit('toggle', c.name)" /></td>
          <td>
            <div class="row nowrap">
              <span class="dot" :class="{ ok: c.hs === 'online', ring: c.hs === 'never' }" :title="t('hs.' + c.hs)"></span>
              <b class="ellipsis">{{ c.name }}</b>
              <span v-if="c.source && c.source !== 'created'" class="pill hide-sm">{{ t('imported') }}</span>
            </div>
          </td>
          <td class="mono hide-sm">{{ c.ip }}</td>
          <td class="muted">{{ ago(c.latest_handshake) }}</td>
          <td v-if="session.cascade" class="hide-sm"><RouteBadge :route="c.route" /></td>
          <td class="num hide-sm">{{ bytes(c.tx_bytes) }}</td>
          <td class="num hide-sm hide-md">{{ bytes(c.rx_bytes) }}</td>
          <td class="w-actions" @click.stop>
            <div class="row-actions">
              <button class="btn ghost sm icon" :data-tip="t('tipQr')" :aria-label="t('tipQr')" @click="emit('qr', c)"><Icon name="qr" :size="16" /></button>
              <button class="btn ghost sm icon" :data-tip="t('tipCopy')" :aria-label="t('tipCopy')" @click="emit('copy', c)"><Icon name="copy" :size="16" /></button>
              <button class="btn ghost sm icon danger" :data-tip="t('tipRemove')" :aria-label="t('tipRemove')" @click="emit('remove', c)"><Icon name="trash" :size="16" /></button>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style>
.w-actions { width: 1%; white-space: nowrap; text-align: right; }
.row-actions { display: flex; gap: 2px; justify-content: flex-end; }
</style>
