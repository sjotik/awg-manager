<script setup>
// Окно по центру или выезжающая панель (drawer); Esc и клик по фону закрывают, фокус остаётся внутри
import { onMounted, onUnmounted, ref } from 'vue'
import Icon from './Icon.vue'

const props = defineProps({ title: String, wide: Boolean, drawer: Boolean })
const emit = defineEmits(['close'])
const box = ref(null)
let prev = null

function key(e) {
  if (e.key === 'Escape') { e.stopPropagation(); emit('close') }
  if (e.key !== 'Tab' || !box.value) return
  const f = [...box.value.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter((x) => !x.disabled)
  if (!f.length) return
  if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus() }
  else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus() }
}
onMounted(() => {
  prev = document.activeElement
  const first = box.value?.querySelector('[autofocus], input, textarea, select') || box.value?.querySelector('button')
  first && first.focus()
})
onUnmounted(() => prev && prev.focus && prev.focus())
</script>

<template>
  <div class="overlay" :class="{ center: !props.drawer }" @mousedown.self="emit('close')" @keydown="key">
    <div v-if="props.drawer" ref="box" class="drawer" role="dialog" aria-modal="true" :aria-label="title">
      <div class="head">
        <slot name="head"><h2 class="grow ellipsis">{{ title }}</h2></slot>
        <button class="btn ghost icon" :aria-label="'close'" @click="emit('close')"><Icon name="x" /></button>
      </div>
      <div class="body"><slot /></div>
    </div>
    <div v-else ref="box" class="modal" :class="{ wide }" role="dialog" aria-modal="true" :aria-label="title">
      <h2 v-if="title">{{ title }}</h2>
      <slot />
      <div v-if="$slots.foot" class="foot"><slot name="foot" /></div>
    </div>
  </div>
</template>
