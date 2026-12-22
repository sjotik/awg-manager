<script setup>
// «?» с всплывающим пояснением: открывается наведением и нажатием (на телефоне — нажатием), Esc и клик мимо закрывают
import { onUnmounted, ref } from 'vue'
defineProps({ text: String, label: String })
const open = ref(false)
const pinned = ref(false)
const root = ref(null)
function outside(e) { if (root.value && !root.value.contains(e.target)) close() }
function key(e) { if (e.key === 'Escape') close() }
function close() { open.value = false; pinned.value = false; document.removeEventListener('mousedown', outside); document.removeEventListener('keydown', key) }
function toggle() {
  pinned.value = !pinned.value
  open.value = pinned.value
  if (pinned.value) { document.addEventListener('mousedown', outside); document.addEventListener('keydown', key) } else close()
}
onUnmounted(close)
</script>

<template>
  <span ref="root" class="hint-pop" @mouseenter="open = true" @mouseleave="!pinned && (open = false)">
    <button type="button" class="help" :aria-label="label || text" :aria-expanded="open" @click="toggle">?</button>
    <span v-if="open" class="hint-pop-box" role="tooltip">{{ text }}</span>
  </span>
</template>

<style>
.hint-pop { position: relative; display: inline-flex; vertical-align: middle; margin-left: 6px; }
.hint-pop-box { position: absolute; left: 50%; top: calc(100% + 8px); transform: translateX(-20%); z-index: 30; width: max-content; max-width: min(360px, 80vw);
  padding: 10px 12px; border-radius: 10px; font-size: 12.5px; font-weight: 400; line-height: 1.45; white-space: normal; text-transform: none; letter-spacing: 0;
  color: var(--text); background: var(--solid); border: 1px solid var(--line-strong); box-shadow: var(--shadow); }
</style>
