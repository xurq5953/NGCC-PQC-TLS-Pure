<script setup lang="ts">
import { useRouter } from 'vue-router';
import type { ComparedRun } from '@/service/pqc/types';
import { usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';
import ExperimentResults from './experiment-results.vue';

defineProps<{ comparisons: ComparedRun[]; readOnly?: boolean }>();
const emit = defineEmits<{ 'open-run': [id: string] }>();
const router = useRouter();
const store = usePqcExperimentStore();
function openGroup(id: string): void {
  void store.openGroup(id);
  void router.replace({ query: { experiment_id: id } });
}
function configure(): void {
  void router.push({ path: '/pqc/dashboard/cockpit', query: { view: 'settings' } });
}
function createNew(): void {
  void router.push(import.meta.env.VITE_PQC_PAYMENT_ENABLED !== 'false' ? '/pqc/payment/workbench' : '/pqc/benchmark');
}
</script>

<template>
  <ExperimentResults
    :read-only="readOnly"
    @open-run="id => emit('open-run', id)"
    @open-group="openGroup"
    @reuse="configure"
    @create="createNew"
  />
</template>
