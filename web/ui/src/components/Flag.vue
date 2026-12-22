<script setup>
// Country flag (PNG from the package: flags/xx.png); the two-letter code if missing.
import { computed, ref, watch } from 'vue'
import { prefs } from '../i18n.js'

const props = defineProps({ cc: { type: String, default: '' }, size: { type: Number, default: 16 } })
const broken = ref(false)
watch(() => props.cc, () => { broken.value = false })
const code = computed(() => (props.cc || '').toUpperCase())
const name = computed(() => countryName(code.value, prefs.lang))
</script>

<script>
export function countryName(cc, lang) {
  if (!cc) return ''
  try { return new Intl.DisplayNames([lang === 'en' ? 'en' : 'ru'], { type: 'region' }).of(cc) || cc } catch { return cc }
}
export function countryList(lang) {
  const out = []
  const A = 65
  for (let i = 0; i < 26; i++) for (let j = 0; j < 26; j++) {
    const cc = String.fromCharCode(A + i, A + j)
    const n = countryName(cc, lang)
    if (n && n !== cc) out.push([cc, n])
  }
  return out.sort((a, b) => a[1].localeCompare(b[1]))
}
</script>

<template>
  <span v-if="code" class="flag" :title="name" :aria-label="name" role="img">
    <img v-if="!broken" :src="`flags/${code.toLowerCase()}.png`" :width="size" :height="Math.round(size * 0.75)" alt="" @error="broken = true" />
    <span v-else class="flag-cc">{{ code }}</span>
  </span>
</template>
