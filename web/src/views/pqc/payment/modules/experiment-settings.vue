<script setup lang="ts">
import SettingsPage from '@/features/benchmark/SettingsPage.vue';
const emit = defineEmits<{ submitted: [id: string] }>();
</script>

<template><SettingsPage @submitted="id => emit('submitted', id)" /></template>
