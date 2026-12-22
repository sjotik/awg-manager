<script setup>
// Data freshness, language, theme, logout; shared by both shells
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { t, prefs } from '../i18n.js'
import { logout } from '../api.js'
import { snap } from '../store.js'
import { confirmLeave } from '../ui.js'
import Icon from './Icon.vue'
import { href } from '../router.js'
import { CLOCK_TICK_MS } from '../limits.js'

const now = ref(Date.now())
let timer
onMounted(() => { timer = setInterval(() => (now.value = Date.now()), CLOCK_TICK_MS) })
onUnmounted(() => clearInterval(timer))
const age = computed(() => (snap.at ? Math.max(0, Math.round((now.value - snap.at) / 1000)) : null))
const stale = computed(() => snap.error || (age.value != null && age.value > 20))
const themes = ['auto', 'light', 'dark']
const themeIcon = computed(() => ({ auto: 'auto', light: 'sun', dark: 'moon' })[prefs.theme])
function nextTheme() { prefs.theme = themes[(themes.indexOf(prefs.theme) + 1) % 3] }
async function out() { if (await confirmLeave()) logout() }
</script>

<template>
  <span class="fresh hide-sm" :title="stale ? t('stale') : ''">
    <span class="dot" :class="stale ? 'warn' : 'ok'"></span>
    {{ stale ? t('stale') : age != null ? t('updated', age) : '' }}
  </span>
  <a class="btn ghost sm icon" :href="href('/docs')" :title="t('docs')" :aria-label="t('docs')"><Icon name="book" /></a>
  <button class="btn ghost sm" :title="t('lang')" @click="prefs.lang = prefs.lang === 'ru' ? 'en' : 'ru'">{{ prefs.lang === 'ru' ? 'EN' : 'RU' }}</button>
  <button class="btn ghost sm icon" :title="t('theme.' + prefs.theme)" :aria-label="t('theme.' + prefs.theme)" @click="nextTheme"><Icon :name="themeIcon" /></button>
  <button class="btn ghost sm icon" :title="t('signOut')" :aria-label="t('signOut')" @click="out"><Icon name="logout" /></button>
</template>
