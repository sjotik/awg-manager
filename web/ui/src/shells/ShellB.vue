<script setup>
// Вариант B «как Marzban»: верхняя панель с вкладками, главная — клиенты со стат-карточками
import Brand from '../components/Brand.vue'
import { computed, ref, defineAsyncComponent } from 'vue'
import { t } from '../i18n.js'
import { session } from '../api.js'
import { route, href } from '../router.js'
import { status } from '../store.js'
import Icon from '../components/Icon.vue'
import TopTools from '../components/TopTools.vue'
import ClientsHomeB from '../views/ClientsHomeB.vue'
import Cascade from '../views/Cascade.vue'
import Traffic from '../views/Traffic.vue'
import Server from '../views/Server.vue'
const Docs = defineAsyncComponent(() => import('../views/Docs.vue'))   // документация — отдельным файлом, грузится при открытии
import NotConfigured from '../views/NotConfigured.vue'
import Topology from '../components/Topology.vue'

const pages = computed(() => ['clients', ...(session.cascade ? ['cascade'] : []), 'traffic', 'server'])
const page = computed(() => (route.parts[0] === 'docs' ? 'docs' : pages.value.includes(route.parts[0]) ? route.parts[0] : 'clients'))
const menu = ref(false)
</script>

<template>
  <div class="shell-b">
    <header class="topnav glass">
      <div class="in">
        <div class="brand"><Brand /><span class="hide-sm">{{ session.package }}</span></div>
        <button class="btn ghost icon burger" :aria-label="t('more')" @click="menu = !menu"><Icon name="menu" /></button>
        <nav class="pills" :class="{ open: menu }" @click="menu = false">
          <a v-for="p in pages" :key="p" :href="href('/' + p)" :class="{ on: page === p }">{{ t('nav.' + p) }}</a>
        </nav>
        <div class="tools"><TopTools /></div>
      </div>
    </header>
    <main class="main">
      <NotConfigured v-if="status && !status.configured" />
      <Docs v-else-if="page === 'docs'" />
      <ClientsHomeB v-else-if="page === 'clients'" />
      <Cascade v-else-if="page === 'cascade'" table show-map />
      <Traffic v-else-if="page === 'traffic'" />
      <div v-else-if="page === 'server'" class="stack">
        <Server />
        <section v-if="!session.cascade" class="card"><Topology /></section>
      </div>
    </main>
  </div>
</template>
