<script setup>
// Project logo, shared by the panel and both services
import logo from '../assets/logo.png'
defineProps({ size: { type: Number, default: 28 } })
</script>

<template>
  <img class="brand-img" :src="logo" alt="" :width="size" :height="size" />
</template>
<style>
.brand-img { flex: none; object-fit: contain; }
</style>
