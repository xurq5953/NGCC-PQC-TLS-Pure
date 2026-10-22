<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import DatasetDrawer from './DatasetDrawer.vue';

const props = defineProps<{
  formatPayload?: (value: string) => string;
  prepareDataset?: () => Promise<boolean>;
}>();
const emit = defineEmits<{ confirmed: []; busy: [value: boolean] }>();
const store = usePqcExperimentStore();
const presets = [1, 5, 20, 100];
const custom = ref(!presets.includes(store.repetitions));
const callScale = computed({
  get: () => (custom.value ? 'custom' : store.repetitions),
  set: (value: number | string) => {
    custom.value = value === 'custom';
    if (!custom.value) store.repetitions = Number(value);
  }
});
watch(
  () => store.repetitions,
  value => {
    if (!presets.includes(value)) custom.value = true;
  }
);
const datasets = ref(false);
const preparing = ref(false);
const error = ref<string | null>(null);
let active = true;
onBeforeUnmount(() => {
  active = false;
});
const invalid = computed(() => {
  if (!Number.isInteger(store.repetitions) || store.repetitions < 1 || store.repetitions > 100)
    return '请输入 1–100 之间的整数调用次数';
  if (store.datasetSource === 'existing') {
    const dataset = store.knownDatasets[store.selectedDatasetIds[0] ?? ''];
    if (!store.selectedDatasetIds.length || (dataset && (dataset.deleted_at || dataset.item_count !== 100)))
      return '请选择一份有效的 100 条测试数据';
  }
  return null;
});
async function generate(): Promise<void> {
  if (preparing.value) return;
  preparing.value = true;
  emit('busy', true);
  error.value = null;
  try {
    const success = props.prepareDataset ? await props.prepareDataset() : await store.createBatches([100], '模拟消息');
    if (!success) {
      error.value = '模拟数据生成失败，请重试';
      return;
    }
    if (!active) return;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '数据准备失败，请重试';
  } finally {
    preparing.value = false;
    emit('busy', false);
  }
}
</script>

<template>
  <main class="lab-stack" data-testid="pqc-business-settings">
    <header class="lab-page-heading">
      <div>
        <h2>{{ prepareDataset ? '准备一组模拟交易' : '准备一组测试消息' }}</h2>
        <p class="mt-2 text-gray-500">设置调用次数和测试数据，也可以直接前往 TLS 设置。</p>
      </div>
    </header>
    <div class="business-grid">
      <section class="lab-panel">
        <header class="lab-section-heading">
          <span class="lab-number">01</span>
          <div>
            <h3>调用规模</h3>
            <p>确定调用次数，使用相同输入比较各个实验组合。</p>
          </div>
        </header>
        <NFormItem label="每个实验组合的 TLS 调用次数">
          <NRadioGroup v-model:value="callScale" :disabled="preparing" aria-label="TLS 调用次数">
            <NSpace>
              <NRadioButton v-for="n in presets" :key="n" :value="n">{{ n }} 次</NRadioButton>
              <NRadioButton value="custom">自定义</NRadioButton>
            </NSpace>
          </NRadioGroup>
        </NFormItem>
        <NFormItem v-if="custom" label="自定义调用次数（1–100）">
          <NInputNumber
            v-model:value="store.repetitions"
            :min="1"
            :max="100"
            :precision="0"
            :disabled="preparing"
            :input-props="{ 'aria-label': '自定义 TLS 调用次数' }"
            class="w-full"
          />
        </NFormItem>
        <p class="lab-callout">
          每组合计划处理 {{ (store.repetitions ?? 0) * 100 }} 条{{ prepareDataset ? '付款指令' : '消息' }}
        </p>
        <p class="mt-3 lab-muted">每次发送 100 条，串行建立新连接并复用同一份数据。</p>
      </section>
      <section class="lab-panel">
        <header class="lab-section-heading">
          <span class="lab-number">02</span>
          <div>
            <h3>{{ prepareDataset ? '模拟交易数据' : '测试消息数据' }}</h3>
            <p>各实验组合使用同一批数据，便于比较。</p>
          </div>
        </header>
        <p v-if="store.datasetSource === 'auto'" class="mb-3">
          {{
            prepareDataset
              ? '点击模拟生成，创建含金额、付款方、收款方和指令编号的 100 条模拟付款指令。未选择数据时，实验使用默认测试消息。'
              : '实验开始时自动生成 100 条测试消息，每条 256 B。'
          }}
        </p>
        <p v-else class="mb-3">
          已选择：{{
            store.knownDatasets[store.selectedDatasetIds[0] ?? '']?.display_name ?? '上次选择的数据（开始时检查）'
          }}
        </p>
        <NSpace>
          <NButton :disabled="preparing" @click="datasets = true">查看 / 选择数据</NButton>
          <NButton
            type="primary"
            :disabled="preparing"
            :loading="preparing"
            data-testid="pqc-simulate"
            @click="generate"
          >
            模拟生成
          </NButton>
        </NSpace>
      </section>
    </div>
    <NAlert v-if="invalid || error || store.settingsError" type="error">
      {{ invalid || error || store.settingsError }}
    </NAlert>
    <div class="lab-toolbar justify-between">
      <p class="lab-muted">业务和 TLS 可独立设置，点击开始实验后执行。</p>
      <NButton
        type="primary"
        size="large"
        :disabled="preparing"
        :loading="preparing"
        data-testid="pqc-business-next"
        @click="emit('confirmed')"
      >
        前往 TLS 设置
      </NButton>
    </div>
    <DatasetDrawer v-model:show="datasets" :format-payload="formatPayload" :payment="!!prepareDataset" />
  </main>
</template>

<style scoped>
.business-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
}
@media (max-width: 900px) {
  .business-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
