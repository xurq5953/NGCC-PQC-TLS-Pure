<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue';
import { useRoute } from 'vue-router';
import BenchmarkPage from '@/features/benchmark/BenchmarkPage.vue';

defineOptions({ name: 'PqcCockpitRoute' });
const route = useRoute();
const legacyEnabled = import.meta.env.VITE_PQC_LEGACY_HISTORY_ENABLED !== 'false';
const LegacyCockpit =
  import.meta.env.VITE_PQC_LEGACY_HISTORY_ENABLED !== 'false'
    ? defineAsyncComponent(() => import('@/features/legacy/Cockpit.vue'))
    : undefined;
const LegacyHistory =
  import.meta.env.VITE_PQC_LEGACY_HISTORY_ENABLED !== 'false'
    ? defineAsyncComponent(() => import('@/features/legacy/Workbench.vue'))
    : undefined;
const legacy = computed(
  () =>
    legacyEnabled &&
    (route.query.experiment_id ||
      route.query.run_id ||
      route.query.dataset_id ||
      ['legacy', 'settings', 'results', 'details'].includes(String(route.query.view)))
);
</script>

<template>
  <div>
    <template v-if="legacy">
      <RouterLink :to="{ path: '/pqc/dashboard/cockpit' }">返回实验驾驶舱</RouterLink>
      <LegacyCockpit v-if="route.query.run_id && route.query.view !== 'details'" />
      <LegacyHistory v-else />
    </template>
    <template v-else>
      <NAlert
        v-if="
          !legacyEnabled &&
          (route.query.run_id || route.query.experiment_id || route.query.dataset_id || route.query.view === 'legacy')
        "
        type="info"
      >
        当前构建未启用旧版历史。新版实验仍可在下方查看。
      </NAlert>
      <BenchmarkPage page="results" />
      <RouterLink v-if="legacyEnabled" :to="{ query: { view: 'legacy' } }">查看旧版实验历史</RouterLink>
    </template>
  </div>
</template>
