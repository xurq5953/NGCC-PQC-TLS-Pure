<script setup lang="ts">
import { ref } from 'vue';
import { useResizeObserver } from '@vueuse/core';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmPicker from './AlgorithmPicker.vue';
import DatasetDrawer from './DatasetDrawer.vue';
import ExperimentSummary from './ExperimentSummary.vue';
const store = usePqcExperimentStore();
defineProps<{ formatPayload?: (value: string) => string }>();
const emit = defineEmits<{ submitted: [id: string] }>();
const datasets = ref(false);
const container = ref<HTMLElement | null>(null);
const compact = ref(false);
useResizeObserver(container, entries => {
  compact.value = (entries[0]?.contentRect.width ?? 1000) < 1000;
});
</script>

<template>
  <main ref="container" class="benchmark-settings" data-testid="pqc-experiment-settings">
    <header class="mb-6">
      <h1 class="text-2xl font-semibold">新建实验</h1>
      <p class="mt-2 text-gray-500">执行完整签名、TLS 传输与接收确认</p>
    </header>
    <div class="settings-grid">
      <div class="min-w-0 space-y-6">
        <NCard title="算法与参数" :loading="store.optionsLoading"><AlgorithmPicker /></NCard>
        <NCard title="测试数据与网络">
          <div class="mb-5">
            <h3 class="mb-2 font-medium">测试数据</h3>
            <p class="mb-3">
              {{
                store.datasetSource === 'auto'
                  ? '开始时自动生成 100 条 × 256 B 测试数据'
                  : `${store.knownDatasets[store.selectedDatasetIds[0] ?? '']?.display_name ?? '所选数据不可访问'} · 100条`
              }}
            </p>
            <NButton :disabled="store.starting || store.creating" @click="datasets = true">选择 / 新建数据</NButton>
          </div>
          <div>
            <h3 class="mb-2 font-medium">网络环境</h3>
            <p class="mb-2 text-xs text-gray-500">
              实际拓扑：{{
                [
                  ...new Set(
                    store.options?.network_profiles
                      .filter(item => store.selectedNetworkIds.includes(item.id))
                      .map(item => item.topology)
                      .filter(Boolean)
                  )
                ].join(' / ') || '尚未确认'
              }}
            </p>
            <div class="flex flex-wrap gap-4">
              <div v-for="item in store.options?.network_profiles ?? []" :key="item.id">
                <NCheckbox
                  :checked="store.selectedNetworkIds.includes(item.id)"
                  :disabled="store.starting || !item.available"
                  @update:checked="
                    checked => {
                      store.selectedNetworkIds = store.selectedNetworkIds.filter(id => id !== item.id);
                      if (checked) store.selectedNetworkIds.push(item.id);
                    }
                  "
                >
                  {{ item.label }}
                </NCheckbox>
                <p class="mt-1 text-xs text-gray-500">
                  {{
                    item.id === 'local'
                      ? '每方向附加0 ms · 不限速 · 丢包0%'
                      : item.id === 'delay20'
                        ? '每方向附加20 ms · 不限速 · 丢包0%'
                        : '每方向50 ms · 10 Mbit/s · 随机丢包1%'
                  }}
                </p>
                <p v-if="!item.available" class="text-xs text-gray-500">{{ item.reason }}</p>
              </div>
            </div>
          </div>
        </NCard>
        <NCard title="执行设置">
          <p class="mb-2">每组合重复次数（1–100）</p>
          <NInputNumber
            v-model:value="store.repetitions"
            :min="1"
            :max="100"
            :precision="0"
            :disabled="store.starting"
          />
          <NSpace class="my-3">
            <NButton
              v-for="n in [1, 5, 20]"
              :key="n"
              size="small"
              :disabled="store.starting"
              @click="store.repetitions = n"
            >
              {{ n }}次
            </NButton>
          </NSpace>
          <p class="text-gray-500">100条/请求 · 新连接 · 串行</p>
        </NCard>
      </div>
      <aside class="min-w-0"><ExperimentSummary :compact="compact" @submitted="id => emit('submitted', id)" /></aside>
    </div>
    <DatasetDrawer v-model:show="datasets" :format-payload="formatPayload" />
  </main>
</template>

<style scoped>
.benchmark-settings {
  container-type: inline-size;
  font-size: 14px;
  min-width: 0;
}
.settings-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 24px;
  align-items: start;
}
@container (max-width: 999px) {
  .settings-grid {
    grid-template-columns: minmax(0, 1fr);
    padding-bottom: 80px;
  }
}
</style>
