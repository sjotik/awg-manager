<script setup>
// App shell: floating side menu, Overview with the topology
import Brand from '../components/Brand.vue'
import { computed, defineAsyncComponent } from 'vue'
import { t } from '../i18n.js'
import { session } from '../api.js'
import { upd, loadUpdate } from '../update.js'
import { route, href } from '../router.js'
import { status, attention } from '../store.js'
import Icon from '../components/Icon.vue'
import TopTools from '../components/TopTools.vue'
import Overview from '../views/Overview.vue'
import Clients from '../views/Clients.vue'
import Cascade from '../views/Cascade.vue'
import Traffic from '../views/Traffic.vue'
import Server from '../views/Server.vue'
loadUpdate()   // last check result (offline) for the "vX available" badge
const Docs = defineAsyncComponent(() => import('../views/Docs.vue'))   // docs are a separate chunk loaded on demand
import NotConfigured from '../views/NotConfigured.vue'
import ServiceSwitch from '../components/ServiceSwitch.vue'
import { configured } from '../api.js'
const none = computed(() => configured().length === 0)      // no configured service

const pages = computed(() => none.value ? ['overview', 'server']
  : ['overview', 'clients', ...(session.cascade ? ['cascade'] : []), 'traffic', 'server'])
const views = { overview: Overview, clients: Clients, cascade: Cascade, traffic: Traffic, server: Server, docs: Docs }
const page = computed(() => (route.parts[0] === 'docs' ? 'docs' : pages.value.includes(route.parts[0]) ? route.parts[0] : 'overview'))
// second level: the client name as is, a server section by its title
const crumb = computed(() => { const p = route.parts[1]; return !p ? null : route.parts[0] === 'server' ? t(p) : p })
</script>

<template>
  <div class="shell">
    <nav class="side glass" :aria-label="t('app')">
      <div class="brand"><Brand /><span>{{ session.package }}</span></div>
      <ServiceSwitch />
      <a v-for="p in pages" :key="p" class="nav" :class="{ on: page === p }" :href="href('/' + p)" :title="t('nav.' + p)">
        <Icon :name="p" /><span>{{ t('nav.' + p) }}</span>
        <span v-if="p === 'overview' && attention.length" class="pill warn badge">{{ attention.length }}</span>
      </a>
      <div class="spacer"></div>
      <div class="ver">
        <div v-if="session.version">{{ session.panel || session.package }} v{{ session.version }}</div>
        <a v-if="upd.info?.newer" :href="href('/server/state')" class="upd-badge">{{ t('updAvailable', upd.info.latest) }}</a>
        <div>created by <a href="https://github.com/sjotik/awg-manager" target="_blank" rel="noopener">sjotik</a></div>
      </div>
    </nav>
    <main class="main">
      <div class="content">
        <header class="topbar">
          <div class="crumbs">
            <a :href="href('/' + page)"><h1>{{ t('nav.' + page) }}</h1></a>
            <template v-if="crumb"><span class="muted">/</span><span class="ellipsis">{{ crumb }}</span></template>
          </div>
          <div class="tools"><TopTools /></div>
        </header>
        <NotConfigured v-if="page === 'overview' && (none || (status && !status.configured))" />
        <NotConfigured v-else-if="page !== 'server' && page !== 'docs' && status && !status.configured" />
        <component :is="views[page]" v-else :key="session.svc" />
      </div>
    </main>
    <nav class="tabbar glass">
      <a v-for="p in pages" :key="p" :class="{ on: page === p }" :href="href('/' + p)"><Icon :name="p" :size="20" />{{ t('nav.' + p) }}</a>
    </nav>
  </div>
</template>
