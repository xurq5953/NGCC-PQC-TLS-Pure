<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useEcharts } from '@/hooks/common/echarts';
import type { ECOption } from '@/hooks/common/echarts';
import { benchmarkValue } from '@/service/pqc/benchmark-analysis';
import { samples } from '@/service/pqc/benchmark-api';
import type { Case } from '@/service/pqc/benchmark-api';

const props = defineProps<{ groupId: string; rows: Case[] }>();
const emit = defineEmits<{ details: [id: string] }>();
const metric = 'tls_phase_observed_ms';
const palette = ['#f7fbff', '#c6dbef', '#6baed6', '#2171b5', '#08306b'];
const percentile = ref<'p50' | 'p95'>('p50');
const selectedCaseIds = ref<string[]>([]);
const selectionNotice = ref('');
const cache = ref(new Map<string, { durations: number[]; count?: number; loading: boolean; error: boolean }>());
let cacheGroup = '';
let initialized = false;
const retry = ref(0);
const colors = ['#3169d7', '#9b5ed0', '#13a8aa', '#e99139', '#d4497f', '#6580a4', '#54a24b', '#a17c62'];
const colorIds = new Map<string, number>();
const colorIndex = (id: string) => {
  if (!colorIds.has(id)) colorIds.set(id, colorIds.size);
  return colorIds.get(id)!;
};
const cdfPanel = ref<HTMLElement | null>(null);
const value = (item: Case) => benchmarkValue(item, metric, percentile.value);
const delay = (item: Case) => item.network_profile?.delay_ms_per_direction;
const loss = (item: Case) => item.network_profile?.loss_percent_per_direction;
const signature = (item: Case) => item.signature_label ?? item.tls_authentication_id;
const kem = (item: Case) => item.kem_label ?? item.key_establishment_id;
const selected = computed(() => props.rows.filter(item => selectedCaseIds.value.includes(item.case_id)));
const loading = computed(() => selected.value.some(item => cache.value.get(item.case_id)?.loading));
const hasData = computed(() => selected.value.some(item => cache.value.get(item.case_id)?.durations.length));
const escape = (text: string) =>
  text.replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]!);
const networkLabel = (item: Case) => {
  if (delay(item) == null || loss(item) == null) return item.network_profile_id;
  const rate = item.network_profile?.rate_mbit_per_direction;
  return `${delay(item)} ms 延迟 · ${loss(item)}% 丢包${rate == null ? '' : ` · ${rate} Mbit/s`}`;
};
const cdfLabel = (item: Case) => `${signature(item)} / ${kem(item)} · ${networkLabel(item)} · ${item.topology}`;
const numericAxes = computed(() => props.rows.every(item => delay(item) != null && loss(item) != null));
const delays = computed(() => [...new Set(props.rows.map(item => delay(item)!))].sort((a, b) => b - a));
const losses = computed(() => [...new Set(props.rows.map(item => loss(item)!))].sort((a, b) => a - b));
const networks = computed(() => [...new Set(props.rows.map(item => item.network_profile_id))]);
const columns = computed(() => (numericAxes.value ? losses.value.map(item => `${item}%`) : networks.value));
const panels = computed(() => {
  const groups = new Map<string, Case[]>();
  for (const item of props.rows) {
    const key = JSON.stringify([item.tls_authentication_id, item.key_establishment_id, item.topology]);
    const group = groups.get(key) ?? [];
    group.push(item);
    groups.set(key, group);
  }
  return [...groups].map(([key, items]) => ({
    key,
    item: items[0],
    rows: numericAxes.value
      ? delays.value.map(ms => ({
          label: `${ms} ms`,
          cells: losses.value.map(percent => items.filter(item => delay(item) === ms && loss(item) === percent))
        }))
      : [{ label: '', cells: networks.value.map(id => items.filter(item => item.network_profile_id === id)) }]
  }));
});

function scaleLimit(max: number): number {
  if (max <= 0) return 1;
  const step = 10 ** Math.floor(Math.log10(max));
  return Math.ceil(max / step) * step;
}
const scale = computed(() => scaleLimit(Math.max(0, ...props.rows.map(item => value(item) ?? 0))));
const ticks = computed(() => [1, 0.75, 0.5, 0.25, 0].map(part => Number((scale.value * part).toPrecision(3))));
function cellColor(item: Case): string | undefined {
  const measurement = value(item);
  if (measurement === null) return undefined;
  const position = Math.min(4, (measurement / scale.value) * 4);
  const index = Math.min(3, Math.floor(position));
  return `color-mix(in srgb, ${palette[index]}, ${palette[index + 1]} ${(position - index) * 100}%)`;
}
function cellLabel(item: Case): string {
  const measurement = value(item);
  return `${signature(item)} / ${kem(item)} · ${networkLabel(item)} · ${item.topology} · ${percentile.value.toUpperCase()} ${measurement === null ? '无有效样本' : `${measurement.toFixed(3)} ms`}`;
}
function selectCase(id: string): void {
  if (!selectedCaseIds.value.includes(id)) updateSelection([...selectedCaseIds.value, id]);
  if (window.matchMedia('(max-width: 1000px)').matches) cdfPanel.value?.scrollIntoView({ block: 'start' });
}

function updateSelection(ids: string[]): void {
  selectionNotice.value = ids.length > 8 ? '同一张 CDF 最多比较 8 个配置。' : '';
  selectedCaseIds.value = ids.slice(0, 8);
}

function retryCase(id: string): void {
  cache.value.delete(id);
  retry.value += 1;
}

watch(
  [
    () => props.groupId,
    () => JSON.stringify(props.rows.map(item => [item.case_id, item.summary.metrics[metric]?.count])),
    selectedCaseIds,
    retry
  ],
  async (_value, _previous, onCleanup) => {
    const controller = new AbortController();
    onCleanup(() => controller.abort());
    if (cacheGroup !== props.groupId) {
      cacheGroup = props.groupId;
      cache.value.clear();
      colorIds.clear();
      initialized = false;
      selectedCaseIds.value = [];
    }
    const valid = new Set(props.rows.map(item => item.case_id));
    for (const id of cache.value.keys()) if (!valid.has(id)) cache.value.delete(id);
    let ids = selectedCaseIds.value.filter(id => valid.has(id));
    if ((!initialized || (selectedCaseIds.value.length && !ids.length)) && props.rows.length) {
      ids = [(props.rows.find(item => value(item) !== null) ?? props.rows[0]).case_id];
      initialized = true;
    }
    if (JSON.stringify(ids) !== JSON.stringify(selectedCaseIds.value)) {
      selectedCaseIds.value = ids;
      return;
    }
    const groupId = props.groupId;
    const queue = selected.value.filter(item => {
      const entry = cache.value.get(item.case_id);
      return !entry || entry.loading || entry.count !== item.summary.metrics[metric]?.count;
    });
    async function worker(): Promise<void> {
      while (queue.length && !controller.signal.aborted) {
        const row = queue.shift()!;
        const entry = {
          durations: [] as number[],
          count: row.summary.metrics[metric]?.count,
          loading: true,
          error: false
        };
        cache.value.set(row.case_id, entry);
        try {
          const values: number[] = [];
          let page = 1;
          let result;
          do {
            result = await samples(groupId, page, { signal: controller.signal }, row.case_id, 100);
            if (controller.signal.aborted) return;
            for (const item of result.items) {
              const time = (item.curl as Record<string, unknown> | undefined)?.[metric];
              if (
                item.case_id === row.case_id &&
                item.status === 'success' &&
                typeof time === 'number' &&
                Number.isFinite(time) &&
                time >= 0
              )
                values.push(time);
            }
            page += 1;
          } while (result.items.length && result.page * result.page_size < result.total);
          cache.value.set(row.case_id, { ...entry, durations: values.sort((a, b) => a - b), loading: false });
        } catch {
          if (!controller.signal.aborted) cache.value.set(row.case_id, { ...entry, loading: false, error: true });
        }
      }
    }
    await Promise.all(Array.from({ length: Math.min(3, queue.length) }, worker));
  },
  { immediate: true }
);

function cdfOptions(): ECOption {
  const max =
    scaleLimit(Math.max(0, ...selected.value.map(item => cache.value.get(item.case_id)?.durations.at(-1) ?? 0))) * 1.02;
  const splitLine = { show: true, lineStyle: { color: '#fff' } };
  const axisLine = { show: false };
  const axisTick = { show: false };
  const axisLabel = { color: '#242424' };
  return {
    animation: false,
    grid: {
      left: 57,
      right: 16,
      top: 10,
      bottom: 56,
      show: true,
      backgroundColor: '#eaeaf2',
      borderWidth: 0
    },
    tooltip: {
      trigger: 'axis',
      confine: true,
      formatter: params => {
        return (Array.isArray(params) ? params : [params])
          .map(item => {
            const point = item.value;
            return Array.isArray(point)
              ? `${escape(String(item.seriesName))}<br />${Number(point[0]).toFixed(3)} ms · 累计概率 ${Number(point[1]).toFixed(3)}`
              : '';
          })
          .join('<br />');
      }
    },
    xAxis: {
      type: 'value',
      min: 0,
      max,
      name: 'Handshake time (ms)',
      nameLocation: 'middle',
      nameGap: 34,
      nameTextStyle: axisLabel,
      axisLabel,
      axisLine,
      axisTick,
      splitLine
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: 1,
      interval: 0.2,
      name: 'Probability',
      nameLocation: 'middle',
      nameGap: 40,
      nameTextStyle: axisLabel,
      axisLabel: { ...axisLabel, showMaxLabel: false },
      axisLine,
      axisTick,
      splitLine
    },
    series: selected.value.map(row => {
      const times = cache.value.get(row.case_id)?.durations ?? [];
      const points = times.length
        ? [
            [0, 0],
            ...times.flatMap((time, index) => (time === times[index + 1] ? [] : [[time, (index + 1) / times.length]])),
            [max, 1]
          ]
        : [];
      return {
        id: row.case_id,
        name: `${cdfLabel(row)} (n=${times.length})`,
        type: 'line',
        data: points,
        step: 'end',
        showSymbol: false,
        lineStyle: {
          color: colors[colorIndex(row.case_id) % colors.length],
          width: 2,
          type: colorIndex(row.case_id) % 2 ? 'dashed' : 'solid'
        }
      };
    })
  };
}
const { domRef, updateOptions } = useEcharts(cdfOptions);
watch([cache, selectedCaseIds], () => void updateOptions(cdfOptions), { deep: true });
</script>

<template>
  <section data-testid="pqc-benchmark-comparison">
    <NEmpty v-if="!rows.length" description="当前筛选条件下没有实验组合" />
    <div v-else class="tls-charts">
      <section class="heatmaps" aria-label="TLS 握手耗时热力图">
        <header class="chart-header">
          <div>
            <h3>TLS 握手耗时热力图</h3>
            <p>共用色阶（ms） · 点击格子添加 CDF 曲线</p>
          </div>
          <NRadioGroup v-model:value="percentile" size="small" aria-label="握手耗时分位数">
            <NRadioButton value="p50">P50</NRadioButton>
            <NRadioButton value="p95">P95</NRadioButton>
          </NRadioGroup>
        </header>
        <div class="heatmap-grid">
          <figure v-for="panel in panels" :key="panel.key">
            <figcaption>
              <strong>{{ signature(panel.item) }}</strong>
              <strong>{{ kem(panel.item) }}</strong>
              <small>{{ panel.item.topology }}</small>
            </figcaption>
            <div class="heatmap-plot">
              <span v-if="numericAxes" class="delay-axis">Delay</span>
              <div class="heatmap-table-wrap">
                <table>
                  <tbody>
                    <tr v-for="row in panel.rows" :key="row.label">
                      <th v-if="numericAxes" scope="row">{{ row.label }}</th>
                      <td v-for="(cases, index) in row.cells" :key="columns[index]">
                        <div class="cell-stack">
                          <button
                            v-for="item in cases"
                            :key="item.case_id"
                            type="button"
                            class="heatmap-cell"
                            :style="{ backgroundColor: cellColor(item) }"
                            :title="cellLabel(item)"
                            :aria-label="cellLabel(item)"
                            :aria-pressed="selectedCaseIds.includes(item.case_id)"
                            :data-case-id="item.case_id"
                            @click="selectCase(item.case_id)"
                          >
                            {{ value(item) === null ? '—' : '' }}
                          </button>
                        </div>
                      </td>
                    </tr>
                  </tbody>
                  <tfoot>
                    <tr>
                      <td v-if="numericAxes"></td>
                      <td v-for="column in columns" :key="column">{{ column }}</td>
                    </tr>
                  </tfoot>
                </table>
                <p class="loss-axis">{{ numericAxes ? '% Loss' : '网络预设' }}</p>
              </div>
              <div
                class="color-scale"
                :style="{ height: `calc(var(--row-height) * ${panel.rows.length})` }"
                aria-hidden="true"
              >
                <i :style="{ background: `linear-gradient(to top, ${palette.join(', ')})` }"></i>
                <span>
                  <b v-for="tick in panel.rows.length === 1 ? [scale, 0] : ticks" :key="tick">{{ tick }}</b>
                </span>
              </div>
            </div>
          </figure>
        </div>
        <p class="chart-note">灰色表示该条件没有有效观测。</p>
      </section>

      <section ref="cdfPanel" class="cdf-panel" data-testid="pqc-tls-cdf">
        <header class="chart-header">
          <div>
            <h3>TLS 握手耗时 CDF</h3>
            <p>TLS 1.3 握手耗时累计分布（CDF）</p>
            <p>原始成功样本的经验累计分布 · 最多叠加 8 个配置</p>
          </div>
        </header>
        <NSelect
          :value="selectedCaseIds"
          multiple
          clearable
          filterable
          :max-tag-count="2"
          aria-label="CDF 比较配置"
          placeholder="选择需要比较的配置"
          :options="rows.map(item => ({ value: item.case_id, label: cdfLabel(item) }))"
          @update:value="updateSelection"
        />
        <p v-if="selectionNotice" role="status" class="chart-note">{{ selectionNotice }}</p>
        <ul class="cdf-states">
          <li v-for="item in selected" :key="item.case_id" :data-cdf-case="item.case_id">
            <i
              :style="{
                borderColor: colors[colorIndex(item.case_id) % colors.length],
                borderTopStyle: colorIndex(item.case_id) % 2 ? 'dashed' : 'solid'
              }"
            />
            <span>
              {{ cdfLabel(item) }} · {{ cache.get(item.case_id)?.durations.length ?? 0 }} 个有效成功样本
              <span v-if="(cache.get(item.case_id)?.durations.length ?? 0) < 20">· 小样本</span>
            </span>
            <span v-if="cache.get(item.case_id)?.loading">读取中…</span>
            <NButton v-else-if="cache.get(item.case_id)?.error" size="tiny" @click="retryCase(item.case_id)">
              读取失败，重试
            </NButton>
            <NButton size="tiny" @click="emit('details', item.case_id)">查看逐轮数据</NButton>
          </li>
        </ul>
        <div class="cdf-content" :aria-busy="loading">
          <div v-show="hasData" ref="domRef" class="cdf-chart" role="img" aria-label="握手耗时累计分布图" />
          <p v-if="loading">正在读取逐轮样本…</p>
          <p v-else-if="!hasData">
            {{ selected.length ? '所选组合暂无有效的成功握手样本。' : '选择配置后展示 CDF 曲线。' }}
          </p>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.tls-charts {
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
  align-items: start;
  gap: 24px;
  padding: 18px;
  background: #fff;
  color: #242424;
}
.chart-header {
  display: flex;
  justify-content: space-between;
  align-items: start;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 16px;
}
.chart-header h3 {
  margin-bottom: 4px;
  font-size: 17px;
  font-weight: 500;
  overflow-wrap: anywhere;
}
.chart-header p,
.chart-note {
  font-size: 12px;
  color: #535760;
}
.heatmap-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 170px), 1fr));
  gap: 24px 14px;
}
figure {
  margin: 0;
  min-width: 0;
}
figcaption {
  text-align: center;
  overflow-wrap: anywhere;
  margin-bottom: 6px;
}
figcaption strong,
figcaption small {
  display: block;
}
figcaption strong {
  font-weight: 500;
  font-size: 13px;
}
figcaption small {
  font-size: 10px;
  color: #535760;
}
.heatmap-plot {
  --row-height: 27px;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: start;
  gap: 5px;
  font-size: 10px;
}
.delay-axis {
  writing-mode: vertical-rl;
  transform: rotate(180deg);
  align-self: center;
}
.heatmap-table-wrap:first-child {
  grid-column: 2;
}
table {
  width: 100%;
  table-layout: fixed;
  border-collapse: collapse;
}
th,
td {
  padding: 0;
  font-weight: 400;
  text-align: center;
  overflow-wrap: anywhere;
}
tbody th {
  width: 33px;
  text-align: right;
  padding-right: 3px;
}
.cell-stack {
  display: flex;
  height: var(--row-height);
  background: #eef0f3;
}
.heatmap-cell {
  flex: 1;
  min-width: 0;
  border: 0;
  padding: 0;
  background: #eef0f3;
  color: #535760;
  cursor: pointer;
}
.heatmap-cell[aria-pressed='true'],
.heatmap-cell:hover,
.heatmap-cell:focus-visible {
  outline: 1px solid #153b6c;
  outline-offset: -2px;
  box-shadow: inset 0 0 0 2px #fff;
  z-index: 1;
}
.loss-axis {
  text-align: center;
  font-size: 11px;
}
.color-scale {
  display: flex;
  gap: 3px;
  line-height: 1;
}
.color-scale i {
  width: 8px;
}
.color-scale span {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}
.color-scale b {
  font-weight: 400;
}
.chart-note {
  margin-top: 12px;
}
.cdf-content {
  display: grid;
  place-items: center;
  min-height: 300px;
  margin-bottom: 8px;
  text-align: center;
}
.cdf-states {
  list-style: none;
  padding: 0;
  margin: 10px 0;
  font-size: 12px;
}
.cdf-states li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin: 6px 0;
  overflow-wrap: anywhere;
}
.cdf-states i {
  width: 18px;
  border-top: 2px solid;
  flex-shrink: 0;
}
.cdf-states li > span:first-of-type {
  flex: 1;
  min-width: 0;
}
.cdf-chart {
  width: 100%;
  height: clamp(300px, 34vw, 480px);
  min-width: 0;
}
@media (max-width: 1000px) {
  .tls-charts {
    grid-template-columns: minmax(0, 1fr);
    padding: 12px;
  }
  .cdf-panel {
    grid-row: 1;
  }
}
</style>
