<script setup>
// Главная варианта B: стат-карточки, свёрнутая полоса схемы, таблица клиентов с полосами трафика
import { computed, ref } from 'vue'
import { t, bytes } from '../i18n.js'
import { session } from '../api.js'
import { href } from '../router.js'
import { status, cascade, onlineCount, snap, attention } from '../store.js'
import Icon from '../components/Icon.vue'
import Topology from '../components/Topology.vue'
import Clients from './Clients.vue'

const s = computed(() => status.value)
const total = computed(() => snap.stats?.total || null)
const mapOpen = ref(false)
</script>

<template>
  <div v-if="s" class="stack">
    <div v-if="attention.length" class="attention">
      <a v-for="(a, i) in attention" :key="i" :href="href(a.to)" :class="a.level"><Icon name="alert" :class="a.level === 'bad' ? 'c-bad' : 'c-warn'" />
        <span class="grow">{{ t(a.key, a.arg) }}</span><Icon name="chevron" /></a>
    </div>
    <div class="grid kpis">
      <a class="card link kpi" :href="href('/server')">
        <span class="label">{{ t('service') }}</span>
        <div class="value"><span class="pill" :class="s.service === 'active' ? 'ok' : 'bad'">{{ s.service === 'active' ? t('running') : t('stopped') }}</span></div>
        <div class="sub mono">{{ s.endpoint }}:{{ s.port }}</div>
      </a>
      <a class="card link kpi" :href="href('/clients', { status: 'online' })">
        <span class="label">{{ t('online') }}</span>
        <div class="value">{{ onlineCount }}<span class="muted"> / {{ s.clients }}</span></div>
        <div class="sub">{{ t('clients') }}</div>
      </a>
      <a class="card link kpi" :href="href('/traffic')">
        <span class="label">{{ t('traffic') }} · {{ t('thisMonth') }}</span>
        <div class="value">{{ total ? bytes(total.total_bytes) : '—' }}</div>
        <div class="sub" v-if="total">↓ {{ bytes(total.downloaded_bytes) }} · ↑ {{ bytes(total.uploaded_bytes) }}</div>
      </a>
      <a v-if="session.cascade" class="card link kpi" :href="href('/cascade')">
        <span class="label">{{ t('cascade') }}</span>
        <div class="value" v-if="cascade?.enabled">{{ cascade.outbounds_alive ?? '…' }}<span class="muted"> / {{ cascade.outbounds_total }}</span></div>
        <div class="value" v-else><span class="pill">{{ t('off') }}</span></div>
        <div class="sub">{{ t('modes.' + (cascade?.balancer || 'ping')) }}</div>
      </a>
      <a v-else class="card link kpi" :href="href('/server')">
        <span class="label">{{ t('network') }}</span><div class="value mono kpi-mono">{{ s.subnet }}</div><div class="sub">{{ s.wan_iface }}</div>
      </a>
    </div>
    <section class="card">
      <div class="row between">
        <h2 class="m0">{{ t('topology') }}</h2>
        <button class="btn ghost sm" @click="mapOpen = !mapOpen">{{ mapOpen ? '▴' : '▾' }}</button>
      </div>
      <div :class="{ 'topo-strip': !mapOpen }"><Topology compact /></div>
    </section>
    <Clients usage as-modal embedded />
  </div>
</template>
