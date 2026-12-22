<script setup>
// The selected service is installed but not set up, or there are none: setup and install right here
import { computed } from 'vue'
import { configured } from '../api.js'
import Services from '../components/Services.vue'

const first = computed(() => configured().length === 0)
</script>

<template>
  <Services :first="first" />
</template>
