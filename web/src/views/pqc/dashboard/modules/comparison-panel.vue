<script setup lang="ts">
import { useRouter } from 'vue-router';
import type { ComparedRun } from '@/service/pqc/types';
import { usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';
import ExperimentResults from './experiment-results.vue';

defineProps<{ comparisons: ComparedRun[] }>();
const emit = defineEmits<{ 'open-run': [id: string] }>();
const router = useRouter();
const store = usePqcExperimentStore();
function openGroup(id: string): void {
  void store.openGroup(id);
  void router.replace({ query: { experiment_id: id } });
}
function configure(): void {
  void router.push({ name: 'pqc_payment_workbench', query: { view: 'settings' } });
}
</script>

<template>
  <ExperimentResults
    @open-run="id => emit('open-run', id)"
    @open-group="openGroup"
    @reuse="configure"
    @create="configure"
  />
</template>
