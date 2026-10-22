<script setup lang="ts">
import BenchmarkPage from '@/features/benchmark/BenchmarkPage.vue';
import { useRoute } from 'vue-router';
const route = useRoute();
const paymentEnabled = import.meta.env.VITE_PQC_PAYMENT_ENABLED !== 'false';
defineOptions({ name: 'PqcBenchmark' });
</script>

<template><BenchmarkPage :page="!paymentEnabled && route.query.step !== 'tls' ? 'business' : 'tls'" /></template>
