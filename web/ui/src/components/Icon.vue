<script setup>
import { ICONS } from '../icons.js'
defineProps({ name: String, size: { type: Number, default: 18 } })
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
       stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="ICONS[name]" /></svg>
</template>
