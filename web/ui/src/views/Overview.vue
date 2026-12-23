<script setup>
import { computed, ref } from 'vue'
import { t, bytes } from '../i18n.js'
import { session } from '../api.js'
import { href } from '../router.js'
import { status, cascade, onlineCount, attention, snap, refreshStats, outbounds } from '../store.js'
import Icon from '../components/Icon.vue'
import Topology from '../components/Topology.vue'

refreshStats()
const onlineOnly = ref(false)
const s = computed(() => status.value)
const month = computed(() => new Date().toISOString().slice(0, 7))
const total = computed(() => snap.stats?.total || null)
const selected = computed(() => outbounds.value.find((o) => o.selected)?.name)
</script>

<template>
  <div v-if="s" class="stack">
    <div v-if="attention.length" class="attention" role="list">
      <a v-for="(a, i) in attention" :key="i" :href="href(a.to)" :class="a.level" role="listitem">
        <Icon name="alert" :class="a.level === 'bad' ? 'c-bad' : 'c-warn'" />
        <span class="grow">{{ t(a.key, a.arg) }}</span><Icon name="chevron" />
      </a>
    </div>

    <div class="grid kpis">
      <a class="card link kpi" :href="href('/server')">
        <div class="row between"><span class="label">{{ t('service') }}</span><Icon name="chevron" class="go" /></div>
        <div class="value"><span class="pill" :class="s.service === 'active' ? 'ok' : 'bad'">{{ s.service === 'active' ? t('running') : t('stopped') }}</span></div>
        <div class="sub">v{{ s.version }}<template v-if="s.engine"> · {{ s.engine }}</template></div>
      </a>
      <a class="card link kpi" :href="href('/clients', { status: 'online' })">
        <div class="row between"><span class="label">{{ t('clients') }}</span><Icon name="chevron" class="go" /></div>
        <div class="value">{{ s.clients }}</div>
        <div class="sub row"><span class="dot" :class="onlineCount ? 'ok' : ''"></span>{{ onlineCount }} {{ t('online') }}</div>
      </a>
      <a v-if="session.cascade" class="card link kpi" :href="href('/cascade')">
        <div class="row between"><span class="label">{{ t('cascade') }}</span><Icon name="chevron" class="go" /></div>
        <template v-if="cascade?.enabled">
          <div class="value">{{ cascade.outbounds_alive ?? '…' }}<span class="muted"> / {{ cascade.outbounds_total }}</span></div>
          <div class="sub">{{ t('modes.' + cascade.balancer) }}<template v-if="selected && cascade.balancer === 'ping'"> · ★ {{ selected }}</template></div>
        </template>
        <template v-else>
          <div class="value"><span class="pill">{{ t('off') }}</span></div>
          <div class="sub">{{ cascade?.outbounds_total || 0 }} {{ t('outbounds').toLowerCase() }}</div>
        </template>
      </a>
      <a v-else class="card link kpi" :href="href('/server')">
        <div class="row between"><span class="label">{{ t('network') }}</span><Icon name="chevron" class="go" /></div>
        <div class="value mono kpi-mono">{{ s.endpoint }}:{{ s.port }}</div>
        <div class="sub mono">{{ s.subnet }}</div>
      </a>
      <a class="card link kpi" :href="href('/traffic', { month })">
        <div class="row between"><span class="label">{{ t('traffic') }} · {{ t('thisMonth') }}</span><Icon name="chevron" class="go" /></div>
        <div class="value">{{ total ? bytes(total.total_bytes) : '—' }}</div>
        <div v-if="total" class="sub">↓ {{ bytes(total.downloaded_bytes) }} · ↑ {{ bytes(total.uploaded_bytes) }}</div>
      </a>
    </div>

    <section class="card">
      <div class="row between topo-head">
        <h2>{{ t('topology') }}</h2>
        <div class="row">
          <div v-if="session.cascade" class="legend hide-sm">
            <span><i></i>{{ t('t.legendCascade') }}</span><span><i class="pin"></i>{{ t('t.legendPin') }}</span>
            <span><i class="direct"></i>{{ t('t.legendDirect') }}</span><span><i class="dead"></i>{{ t('t.legendDead') }}</span>
          </div>
          <div class="seg">
            <button :class="{ on: !onlineOnly }" @click="onlineOnly = false">{{ t('all') }}</button>
            <button :class="{ on: onlineOnly }" @click="onlineOnly = true">{{ t('onlineOnly') }}</button>
          </div>
        </div>
      </div>
      <Topology :online-only="onlineOnly" />
    </section>
  </div>
</template>

<style>
.c-bad { color: var(--bad); } .c-warn { color: var(--warn); }
.kpi-mono { font-size: 18px; }
.topo-head { margin-bottom: 8px; }
.topo-head h2 { margin: 0; }
</style>
