<script setup>
// Выбранный сервис установлен, но не настроен, или сервисов нет совсем: настройка и установка — здесь же
import { computed } from 'vue'
import { configured } from '../api.js'
import Services from '../components/Services.vue'

const first = computed(() => configured().length === 0)
</script>

<template>
  <Services :first="first" />
</template>
