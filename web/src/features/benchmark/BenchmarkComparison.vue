<script setup lang="ts">
import { computed, ref } from 'vue';
import type { Case } from '@/service/pqc/benchmark-api';
import { BENCHMARK_METRICS, benchmarkMatrix, benchmarkValue } from '@/service/pqc/benchmark-analysis';
import type { BenchmarkMetric } from '@/service/pqc/benchmark-analysis';
import ExperimentChart from './ResultChart.vue';

const props = defineProps<{ rows: Case[] }>();
const emit = defineEmits<{ select: [id: string] }>();
const view = ref('heatmap');
const metric = ref<BenchmarkMetric>('online_elapsed_ms');
const percentile = ref<'p50' | 'p95'>('p50');
const colors = ref(true);
const labels = ref(true);
const logarithmic = ref(false);
const order = ref('ordinal');
const selectedMetric = computed(() => BENCHMARK_METRICS.find(item => item.key === metric.value)!);
const matrix = computed(() => benchmarkMatrix(props.rows));
const value = (item: Case): number | null => benchmarkValue(item, metric.value, percentile.value);
const observed = computed(() => props.rows.filter(item => value(item) !== null));
const range = computed(() => {
  const values = observed.value.map(item => value(item)!);
  return values.length ? { min: Math.min(...values), max: Math.max(...values) } : null;
});
const label = computed(
  () =>
    `${selectedMetric.value.label}${metric.value === 'confirmed_throughput' ? '' : ` · ${percentile.value.toUpperCase()}`}`
);
const chartRows = computed(() =>
  observed.value
    .filter(item => !logarithmic.value || value(item)! > 0)
    .map(item => ({
      id: item.case_id,
      ordinal: props.rows.indexOf(item) + 1,
      signature: `${item.signature.algorithm_id} ${item.signature.parameter_set_id}`,
      parameterSet: item.signature.parameter_set_id,
      implementation: item.signature.implementation_id,
      tls: `${item.key_establishment_id} / ${item.tls_authentication_id} / ${item.network_profile_id} / ${item.topology}`,
      value: value(item)!,
      color: '#3159b8'
    }))
    .sort((a, b) =>
      order.value === 'ascending'
        ? a.value - b.value || a.ordinal - b.ordinal
        : order.value === 'descending'
          ? b.value - a.value || a.ordinal - b.ordinal
          : a.ordinal - b.ordinal
    )
);
function number(input: number | null): string {
  return input === null ? '—' : input.toLocaleString('zh-CN', { maximumFractionDigits: input < 1 ? 6 : 3 });
}
function style(item: Case): Record<string, string> {
  if (!colors.value || value(item) === null || !range.value) return {};
  const { min, max } = range.value;
  const ratio = max === min ? 0.5 : (value(item)! - min) / (max - min);
  const start = [239, 245, 255],
    end = [36, 85, 219];
  return {
    backgroundColor: `rgb(${start.map((channel, index) => Math.round(channel + (end[index] - channel) * ratio)).join(',')})`,
    color: ratio > 0.62 ? '#fff' : '#172b4d'
  };
}
function description(item: Case): string {
  const reason =
    metric.value === 'confirmed_throughput'
      ? item.summary.throughput_reason
      : item.summary.metrics[metric.value]?.reason;
  return `${item.signature.parameter_set_id} / ${item.signature.implementation_id} · ${item.key_establishment_id} / ${item.tls_authentication_id} / ${item.network_profile_id} · ${label.value}: ${number(value(item))} ${selectedMetric.value.unit}${value(item) === null ? ` · ${reason ?? '没有可绘制的有效观测，查看明细'} ` : ''}`;
}
</script>

<template>
  <section data-testid="pqc-benchmark-comparison">
    <div class="lab-toolbar">
      <NRadioGroup v-model:value="view" size="small">
        <NRadioButton value="heatmap">矩阵热图</NRadioButton>
        <NRadioButton value="bar">条形对比</NRadioButton>
      </NRadioGroup>
      <NCheckbox v-if="view === 'heatmap'" v-model:checked="colors">颜色映射</NCheckbox>
      <NCheckbox v-if="view === 'heatmap'" v-model:checked="labels">数值标签</NCheckbox>
      <NCheckbox v-if="view === 'bar'" v-model:checked="logarithmic">对数刻度</NCheckbox>
      <NSelect
        v-if="view === 'bar'"
        v-model:value="order"
        aria-label="图表排序"
        :options="[
          { value: 'ordinal', label: '组合顺序' },
          { value: 'ascending', label: '数值升序' },
          { value: 'descending', label: '数值降序' }
        ]"
      />
    </div>
    <div class="lab-toolbar">
      <NSelect
        v-model:value="metric"
        :options="BENCHMARK_METRICS.map(item => ({ value: item.key, label: `${item.label} · ${item.unit}` }))"
        aria-label="比较指标"
      />
      <NRadioGroup v-if="metric !== 'confirmed_throughput'" v-model:value="percentile" size="small">
        <NRadioButton value="p50">P50</NRadioButton>
        <NRadioButton value="p95">P95</NRadioButton>
      </NRadioGroup>
    </div>
    <p class="lab-muted mb-4">{{ selectedMetric.hint }}</p>
    <p class="lab-muted mb-4">
      {{ observed.length }} 个有效观测 / {{ rows.length }} 个筛选组合 · 小于 20 个有效样本仅作实验观察
    </p>
    <template v-if="view === 'heatmap'">
      <div class="heatmap-heading">
        <span>消息签名 × 密钥建立 / 认证 / 网络</span>
        <span v-if="range">
          {{ number(range.min) }}
          <i v-if="colors" class="range-gradient" />
          {{ number(range.max) }} {{ selectedMetric.unit }}
        </span>
      </div>
      <div class="matrix-scroll" tabindex="0" aria-label="横向滚动查看全部组合">
        <table class="matrix-table" :style="{ minWidth: `${164 + matrix.columns.length * 150}px` }">
          <caption class="sr-only">{{ label }}，每格独立展示一个实验组合</caption>
          <thead>
            <tr>
              <th scope="col">消息签名</th>
              <th v-for="column in matrix.columns" :key="column.key" scope="col">
                <strong>{{ column.label }}</strong>
                <small>{{ column.authentication }}</small>
                <small>{{ column.network }} · {{ column.topology }}</small>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in matrix.rows" :key="row.key">
              <th scope="row">
                <strong>{{ row.parameter_set_id }}</strong>
                <small>{{ row.algorithm_id }} · {{ row.implementation_id }}</small>
              </th>
              <td v-for="(cases, index) in row.cells" :key="matrix.columns[index].key">
                <button
                  v-for="item in cases"
                  :key="item.case_id"
                  type="button"
                  class="heatmap-cell"
                  :style="style(item)"
                  :title="description(item)"
                  :aria-label="description(item)"
                  :data-case-id="item.case_id"
                  @click="emit('select', item.case_id)"
                >
                  <span v-if="labels || value(item) === null">{{ number(value(item)) }}</span>
                  <small>#{{ rows.indexOf(item) + 1 }}</small>
                </button>
                <span v-if="!cases.length" class="lab-muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="lab-muted my-3">— 表示无有效观测；颜色只映射当前指标的最小值与最大值。点击单元格查看该组合逐轮数据。</p>
    </template>
    <template v-else>
      <p v-if="logarithmic" class="lab-muted mb-3">对数刻度不显示零值；切换矩阵或关闭对数刻度可查看。</p>
      <ExperimentChart
        v-if="chartRows.length"
        :rows="chartRows"
        :metric="label"
        :unit="selectedMetric.unit"
        :logarithmic="logarithmic"
        :description="selectedMetric.hint"
        locale="zh-CN"
        @select="id => emit('select', id)"
      />
      <NEmpty v-else description="当前筛选条件下没有可绘制的有效观测" />
    </template>
  </section>
</template>

<style scoped>
.heatmap-heading {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
  color: var(--lab-muted);
  font-size: 11px;
}
.range-gradient {
  display: inline-block;
  width: 104px;
  height: 8px;
  margin: 0 8px;
  border-radius: 3px;
  background: linear-gradient(90deg, #eff5ff, #2455db);
}
.matrix-scroll {
  overflow: auto;
  max-height: 640px;
  border: 1px solid var(--lab-border);
  border-radius: 8px;
}
.matrix-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12px;
}
.matrix-table th {
  text-align: left;
  font-weight: 400;
  padding: 14px 12px;
  background: var(--lab-surface);
  border-bottom: 1px solid var(--lab-border);
}
.matrix-table thead th {
  position: sticky;
  top: 0;
  z-index: 2;
  color: var(--lab-muted);
}
.matrix-table tbody th {
  position: sticky;
  left: 0;
  z-index: 1;
  width: 164px;
}
.matrix-table strong {
  font-weight: 500;
}
.matrix-table small {
  display: block;
  margin-top: 4px;
  color: var(--lab-muted);
  font-size: 10px;
}
.matrix-table td {
  padding: 3px;
  border-bottom: 1px solid var(--lab-border);
  text-align: center;
}
.heatmap-cell {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  min-height: 46px;
  border: 0;
  border-radius: 3px;
  background: var(--lab-background);
  color: var(--lab-text);
  cursor: pointer;
}
.heatmap-cell small {
  color: inherit;
  opacity: 0.75;
}
.heatmap-cell:focus-visible {
  outline: 2px solid var(--lab-primary);
  outline-offset: -3px;
}
</style>
