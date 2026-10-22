<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import DatasetDrawer from './DatasetDrawer.vue';

const props = defineProps<{
  formatPayload?: (value: string) => string;
  prepareDataset?: () => Promise<boolean>;
}>();
const emit = defineEmits<{ confirmed: []; busy: [value: boolean] }>();
const store = usePqcExperimentStore();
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
    if (!dataset || dataset.deleted_at || dataset.item_count !== 100) return '请选择一份有效的 100 条测试数据';
  }
  return null;
});
async function confirm(): Promise<void> {
  if (invalid.value || preparing.value) return;
  preparing.value = true;
  emit('busy', true);
  error.value = null;
  try {
    if (store.datasetSource === 'auto' && props.prepareDataset && !(await props.prepareDataset())) {
      error.value = '模拟数据生成失败，请重试';
      return;
    }
    if (active) emit('confirmed');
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
        <span class="lab-kicker">{{ prepareDataset ? 'PAYMENT WORKBENCH' : 'BENCHMARK DATA' }}</span>
        <h2>{{ prepareDataset ? '准备一组模拟交易' : '准备一组测试消息' }}</h2>
        <p class="mt-2 text-gray-500">先确定调用次数和测试数据，确认后配置 TLS。</p>
      </div>
    </header>
    <div class="lab-grid">
      <div class="lab-stack">
        <section class="lab-panel">
          <header class="lab-section-heading">
            <span class="lab-number">01</span>
            <div>
              <h3>调用规模</h3>
              <p>确定调用次数，使用相同输入比较各个实验组合。</p>
            </div>
          </header>
          <NFormItem label="每个实验组合的 TLS 调用次数">
            <NInputNumber
              v-model:value="store.repetitions"
              :min="1"
              :max="100"
              :precision="0"
              :disabled="preparing"
              class="w-full"
            />
          </NFormItem>
          <NSpace class="mb-4">
            <NButton v-for="n in [1, 5, 20, 100]" :key="n" :disabled="preparing" @click="store.repetitions = n">
              {{ n }} 次
            </NButton>
          </NSpace>
          <p>每组合 {{ store.repetitions ?? 0 }} 次 TLS 调用 · {{ (store.repetitions ?? 0) * 100 }} 条计划处理指令</p>
          <p class="mt-2 text-gray-500">
            当前每次调用发送 100 条指令，使用新连接串行执行；各次调用复用同一份数据，便于比较。
          </p>
        </section>
        <section class="lab-panel">
          <header class="lab-section-heading">
            <span class="lab-number">02</span>
            <div>
              <h3>{{ prepareDataset ? '模拟交易数据' : '测试消息数据' }}</h3>
              <p>选择已有批次，或自动生成 100 条{{ prepareDataset ? '模拟付款指令' : '测试消息' }}。</p>
            </div>
          </header>
          <p v-if="store.datasetSource === 'auto'" class="mb-3">
            {{
              prepareDataset
                ? '确认后自动生成模拟金额、付款方、收款方和指令编号，共 100 条模拟付款指令。'
                : '实验开始时自动生成 100 条测试消息，每条 256 B。'
            }}
          </p>
          <p v-else class="mb-3">
            已选择：{{ store.knownDatasets[store.selectedDatasetIds[0] ?? '']?.display_name ?? '数据不可访问' }}
          </p>
          <NSpace>
            <NButton :disabled="preparing" @click="datasets = true">查看 / 选择数据</NButton>
            <NButton v-if="store.datasetSource === 'existing'" :disabled="preparing" @click="store.selectDataset(null)">
              改为自动生成
            </NButton>
          </NSpace>
        </section>
      </div>
      <aside class="lab-panel lab-sticky">
        <h3 class="mb-6 font-medium">业务概览</h3>
        <div class="lab-summary-number">{{ store.repetitions ?? 0 }}</div>
        <p class="lab-muted">每组合 TLS 调用次数</p>
        <dl class="lab-summary-rows">
          <div>
            <dt>每次处理</dt>
            <dd>100 条指令</dd>
          </div>
          <div>
            <dt>每组合计划处理</dt>
            <dd>{{ (store.repetitions ?? 0) * 100 }} 条</dd>
          </div>
          <div>
            <dt>数据来源</dt>
            <dd>{{ store.datasetSource === 'auto' ? '自动生成' : '已有批次' }}</dd>
          </div>
        </dl>
        <p class="lab-callout">确认业务 → 选择算法 → 对比结果</p>
        <p class="lab-muted mt-3">此步骤准备测试数据；TLS 设置页确认后才启动实验。</p>
      </aside>
    </div>
    <NAlert v-if="invalid || error || store.settingsError" type="error">
      {{ invalid || error || store.settingsError }}
    </NAlert>
    <div class="flex justify-end">
      <NButton
        type="primary"
        size="large"
        :disabled="!!invalid || store.optionsLoading || preparing"
        :loading="preparing"
        data-testid="pqc-business-next"
        @click="confirm"
      >
        确认业务设置，下一步
      </NButton>
    </div>
    <DatasetDrawer v-model:show="datasets" :format-payload="formatPayload" />
  </main>
</template>
