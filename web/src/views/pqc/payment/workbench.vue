<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue';
import { useRoute } from 'vue-router';
import BenchmarkPage from '@/features/benchmark/BenchmarkPage.vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import { createDataset } from '@/service/pqc/benchmark-api';
import { encodePaymentDataset, describePaymentPayload } from '../../../../../applications/payment/frontend';
import { ref } from 'vue';
const store = usePqcExperimentStore();
const preparing = ref(false);
const paymentError = ref<string | null>(null);
async function prepare(): Promise<void> {
  if (preparing.value || store.starting) return;
  preparing.value = true;
  paymentError.value = null;
  try {
    const encoded = encodePaymentDataset(crypto.getRandomValues(new Uint32Array(1))[0]!);
    const value = await createDataset('模拟付款指令', encoded.items, encoded.metadata);
    store.knownDatasets[value.dataset_id] = value;
    store.selectDataset(value.dataset_id);
    await store.loadDatasets(1);
  } catch (error) {
    paymentError.value = error instanceof Error ? error.message : '数据准备失败';
  } finally {
    preparing.value = false;
  }
}
const route = useRoute();
const LegacyHistory =
  import.meta.env.VITE_PQC_LEGACY_HISTORY_ENABLED !== 'false'
    ? defineAsyncComponent(() => import('@/features/legacy/Workbench.vue'))
    : null;
const legacy = computed(
  () => !!LegacyHistory && (route.query.experiment_id || route.query.run_id || route.query.view === 'legacy')
);
defineOptions({ name: 'PqcPaymentWorkbench' });
</script>

<template>
  <div>
    <p class="mb-3 text-gray-500">模拟指令确认</p>
    <NButton
      v-if="!legacy && !route.query.group_id"
      class="mb-3"
      :loading="preparing"
      :disabled="store.starting || preparing"
      @click="prepare"
    >
      生成并选用100条模拟付款指令
    </NButton>
    <NAlert v-if="paymentError" type="error" class="mb-3">{{ paymentError }}</NAlert>
    <component :is="LegacyHistory" v-if="legacy" />
    <BenchmarkPage v-else :format-payload="describePaymentPayload" confirmation-label="已确认模拟指令" />
    <RouterLink v-if="LegacyHistory && !legacy" :to="{ query: { view: 'legacy' } }">查看旧付款历史</RouterLink>
  </div>
</template>
