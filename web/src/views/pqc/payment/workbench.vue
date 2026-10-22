<script setup lang="ts">
import BenchmarkPage from '@/features/benchmark/BenchmarkPage.vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import { createDataset } from '@/service/pqc/benchmark-api';
import { encodePaymentDataset, describePaymentPayload } from '../../../../../applications/payment/frontend';
import { ref } from 'vue';
const store = usePqcExperimentStore();
const preparing = ref(false);
const paymentError = ref<string | null>(null);
async function prepare(): Promise<boolean> {
  if (preparing.value || store.starting) return false;
  preparing.value = true;
  paymentError.value = null;
  try {
    const encoded = encodePaymentDataset(crypto.getRandomValues(new Uint32Array(1))[0]!);
    const value = await createDataset('模拟付款指令', encoded.items, encoded.metadata);
    store.knownDatasets[value.dataset_id] = value;
    store.selectDataset(value.dataset_id);
    await store.loadDatasets(1);
    return true;
  } catch (error) {
    paymentError.value = error instanceof Error ? error.message : '数据准备失败';
    return false;
  } finally {
    preparing.value = false;
  }
}
defineOptions({ name: 'PqcPaymentWorkbench' });
</script>

<template>
  <div>
    <NAlert v-if="paymentError" type="error" class="mb-3">{{ paymentError }}</NAlert>

    <BenchmarkPage
      page="business"
      :prepare-dataset="prepare"
      :format-payload="describePaymentPayload"
      confirmation-label="已确认模拟指令"
    />
  </div>
</template>
