<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useElementSize, useScroll } from '@vueuse/core';
import type { Case, StageBreakdown } from '@/service/pqc/benchmark-api';
import { caseSignatureLabel } from '@/service/pqc/benchmark-analysis';

const props = defineProps<{ rows: Case[]; tls: boolean }>();
const percentile = ref<'p50' | 'p95'>('p50');
const checked = ref<string[]>([]);
const edited = ref(false);
const scroller = ref<HTMLElement>();
const chartTable = ref<HTMLTableElement>();
const pickerOpen = ref(props.rows.length <= 6);
const viewport = useElementSize(scroller);
const tableSize = useElementSize(chartTable);
const { x: scrollLeft } = useScroll(scroller);
const kem = (row: Case) => row.kem_label ?? row.key_establishment_id;
const network = (row: Case) =>
  ({ local: '本地基线', delay20: '附加延迟 20 ms', limited: '受限网络' })[row.network_profile_id] ??
  row.network_profile_id;
const condition = (row: Case) =>
  [row.signature?.implementation_id, row.signature ? row.tls_authentication_id : '', network(row), row.topology]
    .filter(Boolean)
    .join(' · ');

watch(
  () => props.rows,
  rows => {
    if (edited.value) return;
    const distinct = new Set<string>();
    const initial = rows.filter(row => {
      const key = JSON.stringify([caseSignatureLabel(row), kem(row)]);
      if (distinct.has(key)) return false;
      distinct.add(key);
      return true;
    });
    checked.value = [...new Set([...initial, ...rows])].slice(0, 3).map(row => row.case_id);
  },
  { immediate: true }
);
const selected = computed(() => props.rows.filter(row => checked.value.includes(row.case_id)));
function toggle(id: string): void {
  edited.value = true;
  checked.value = checked.value.includes(id) ? checked.value.filter(key => key !== id) : [...checked.value, id];
}
function selectAll(all: boolean): void {
  edited.value = true;
  checked.value = all ? props.rows.map(row => row.case_id) : [];
}
const operations = computed(
  () =>
    [
      { key: 'keygen', label: '密钥生成', color: '#2673b8' },
      { key: 'sign', label: props.tls ? '签名' : '业务签名', color: '#9360af' },
      { key: 'verify', label: props.tls ? '验签' : '业务验签', color: '#ce8031' },
      { key: 'encaps', label: '封装（加密）', color: '#15837b' },
      { key: 'decaps', label: '解封装', color: '#bd5468' },
      { key: 'derive', label: '共享密钥派生', color: '#6272b7' },
      { key: 'other', label: '其他操作 / 网络传输', color: '#8896a9' }
    ] as const
);
const transport = [
  { key: 'tcp_connect_observed_ms', label: 'TCP 连接', color: '#397aa1' },
  { key: 'tls_phase_observed_ms', label: 'TLS 握手', color: '#63846a' },
  { key: 'post_tls_exchange_ms', label: '请求与确认', color: '#b67e48' }
];
function opValue(point: StageBreakdown | null, key: (typeof operations.value)[number]['key']) {
  return key === 'other' ? point?.other_ms : point?.operations_ms[key];
}
const columns = computed(() =>
  selected.value.map(row => {
    const point = row.summary.stage_breakdown?.[percentile.value] ?? null;
    const measured = point?.other_ms != null;
    const segments = measured
      ? operations.value.map(op => ({ ...op, ms: opValue(point, op.key) }))
      : transport.map(op => ({ ...op, ms: point?.transport_ms[op.key] }));
    const total = point?.total_ms ?? 0;
    const valid = segments.filter(s => s.ms != null && s.ms > 0);
    // An unavailable decomposition stays blank. Never rescale partial data to 100%.
    const sum = valid.reduce((n, s) => n + s.ms!, 0);
    return { row, point, measured, segments: sum <= total + 0.000001 ? valid : [] };
  })
);
const showFallback = computed(() => columns.value.some(c => c.point && !c.measured));
const legend = computed(() =>
  [...operations.value, ...transport].filter(op => columns.value.some(c => c.segments.some(s => s.key === op.key)))
);
function time(ms: number): string {
  if (ms > 0 && ms < 0.001) return `${Number((ms * 1e6).toPrecision(3))} ns`;
  if (ms > 0 && ms < 1) return `${Number((ms * 1000).toPrecision(3))} µs`;
  return `${Number(ms.toFixed(3)).toLocaleString('en-US', { maximumFractionDigits: 3 })} ms`;
}
function share(ms: number, total: number): string {
  const percent = (ms / total) * 100;
  return percent > 0 && percent < 0.01 ? '<0.01%' : `${Number(percent.toFixed(2))}%`;
}
function scroll(direction: number): void {
  scroller.value?.scrollBy({ left: direction * 224, behavior: 'smooth' });
}
</script>

<template>
  <section class="stages" aria-label="阶段分析">
    <header class="stage-head">
      <div>
        <h3>算法耗时构成</h3>
        <p>
          {{
            tls ? '以一次完整 TLS 请求的总耗时为 100%。' : '以一次在线链路的总耗时为 100%。'
          }}各项取自总耗时位于所选分位的同一成功轮次。
        </p>
      </div>
      <NRadioGroup v-model:value="percentile" size="small" aria-label="阶段分析分位数">
        <NRadioButton value="p50">P50</NRadioButton>
        <NRadioButton value="p95">P95</NRadioButton>
      </NRadioGroup>
    </header>
    <div v-if="rows.length" class="picker">
      <div class="picker-head">
        <strong>
          对比组合
          <small>已选 {{ selected.length }} / {{ rows.length }}</small>
        </strong>
        <div class="picker-actions">
          <template v-if="pickerOpen">
            <button type="button" @click="selectAll(true)">全选</button>
            <button type="button" @click="selectAll(false)">清空</button>
          </template>
          <button type="button" :aria-expanded="pickerOpen" @click="pickerOpen = !pickerOpen">
            {{ pickerOpen ? '收起选择' : '选择组合' }}
          </button>
        </div>
      </div>
      <div v-if="pickerOpen" class="choices">
        <label v-for="row in rows" :key="row.case_id" :class="{ chosen: checked.includes(row.case_id) }">
          <input type="checkbox" :checked="checked.includes(row.case_id)" @change="toggle(row.case_id)" />
          <span>
            <b>{{ caseSignatureLabel(row) }} / {{ kem(row) }}</b>
            <small>{{ condition(row) }}</small>
          </span>
        </label>
      </div>
    </div>
    <NEmpty
      v-if="!selected.length"
      :description="rows.length ? '勾选上方组合开始对比' : '当前筛选条件下没有实验组合'"
    />
    <template v-else>
      <div class="chart-head">
        <h4>{{ percentile.toUpperCase() }} 耗时与占比</h4>
        <div v-if="tableSize.width.value > viewport.width.value + 1" class="scroll-tools">
          <button :disabled="scrollLeft < 1" aria-label="向左查看组合" @click="scroll(-1)">←</button>
          <button
            :disabled="scrollLeft + viewport.width.value >= tableSize.width.value - 1"
            aria-label="向右查看组合"
            @click="scroll(1)"
          >
            →
          </button>
        </div>
      </div>
      <p v-if="showFallback" class="note">
        标为“传输阶段”的列按已记录的 TCP、TLS 和请求耗时绘制。缺少完整操作计时时，其他操作与网络的占比显示为“—”。
      </p>
      <div v-if="legend.length" class="legend">
        <span v-for="op in legend" :key="op.key">
          <i class="swatch" :style="{ background: op.color }" />
          {{ op.label }}
        </span>
      </div>
      <div ref="scroller" class="scroll-area" role="region" aria-label="算法阶段对比，可横向滚动" tabindex="0">
        <table ref="chartTable" :style="{ minWidth: `calc(var(--axis-width) + ${columns.length} * 210px)` }">
          <colgroup>
            <col class="axis-col" />
            <col v-for="c in columns" :key="c.row.case_id" />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">算法组合</th>
              <th v-for="c in columns" :key="c.row.case_id" scope="col">
                <strong>{{ caseSignatureLabel(c.row) }}</strong>
                <span>{{ kem(c.row) }}</span>
                <small>{{ condition(c.row) }}</small>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr class="total">
              <th scope="row">总耗时</th>
              <td v-for="c in columns" :key="c.row.case_id">
                <b>{{ c.point ? time(c.point.total_ms) : '—' }}</b>
                <small>
                  {{
                    c.point ? `第 ${c.point.repeat_index} 轮 · ${c.measured ? '密码操作' : '传输阶段'}` : '无有效样本'
                  }}
                </small>
              </td>
            </tr>
            <tr class="plot-row">
              <th scope="row">
                <div class="scale">
                  <span>100%</span>
                  <span>50%</span>
                  <span>0%</span>
                </div>
              </th>
              <td v-for="c in columns" :key="c.row.case_id">
                <div class="plot" :aria-label="`${caseSignatureLabel(c.row)} 耗时占比`">
                  <div v-if="c.point && c.segments.length" class="bar">
                    <i
                      v-for="s in c.segments"
                      :key="s.key"
                      :style="{ height: (s.ms! / c.point.total_ms) * 100 + '%', background: s.color }"
                      :title="`${s.label} · ${time(s.ms!)} · ${share(s.ms!, c.point.total_ms)}`"
                    />
                  </div>
                  <span v-else>暂无分项</span>
                </div>
              </td>
            </tr>
            <tr v-for="op in operations" :key="op.key">
              <th scope="row">
                <i class="swatch" :style="{ background: op.color }" />
                {{ op.label }}
              </th>
              <td v-for="c in columns" :key="c.row.case_id">
                <template v-if="c.point && opValue(c.point, op.key) != null">
                  <b>{{ time(opValue(c.point, op.key)!) }}</b>
                  <span class="share">{{ share(opValue(c.point, op.key)!, c.point.total_ms) }}</span>
                </template>
                <span v-else class="missing">—</span>
              </td>
            </tr>
            <tr class="section-row">
              <th scope="row">传输阶段</th>
              <td :colspan="columns.length">握手耗时包含其中的密码操作</td>
            </tr>
            <tr v-for="op in transport" :key="op.key">
              <th scope="row">
                <i class="swatch" :style="{ background: op.color }" />
                {{ op.label }}
              </th>
              <td v-for="c in columns" :key="c.row.case_id">
                <template v-if="c.point && c.point.transport_ms[op.key] != null">
                  <b>{{ time(c.point.transport_ms[op.key]) }}</b>
                  <span class="share">{{ share(c.point.transport_ms[op.key], c.point.total_ms) }}</span>
                </template>
                <span v-else class="missing">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="note">“—”表示本轮未采集或未执行。密钥生成统计握手中的临时密钥，证书准备在实验计时之前完成。</p>
    </template>
  </section>
</template>

<style scoped>
.stages {
  --axis-width: 168px;
  min-width: 0;
  color: var(--lab-text);
}
.stage-head,
.picker-head,
.chart-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.stage-head {
  margin: 6px 0 18px;
}
h3,
h4,
p {
  margin: 0;
}
h3 {
  font-size: 20px;
}
h4 {
  font-size: 16px;
}
.stage-head p,
.note,
small,
.share,
.missing {
  color: var(--lab-muted);
}
.stage-head p,
.note {
  font-size: 13px;
  line-height: 1.65;
}
.picker {
  padding: 12px;
  border: 1px solid var(--lab-border);
  border-radius: 9px;
}
small {
  font-size: 12px;
  font-weight: 400;
}
.picker-head small {
  margin-left: 6px;
}
.picker-actions,
.legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.picker-head button,
.scroll-tools button {
  background: var(--lab-surface);
  border: 1px solid var(--lab-border);
  border-radius: 5px;
  padding: 4px 10px;
  color: var(--lab-primary);
}
.scroll-tools button:disabled {
  color: var(--lab-muted);
  opacity: 0.5;
}
.legend {
  margin: 8px 0 12px;
  gap: 6px 15px;
  font-size: 13px;
}
.choices {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr));
  gap: 6px;
  max-height: 175px;
  overflow-y: auto;
  margin-top: 8px;
}
.choices label {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 7px 10px;
  border-radius: 5px;
  border: 1px solid var(--lab-border);
  cursor: pointer;
}
.choices b,
th strong,
th span,
th small,
.total small {
  display: block;
}
.choices b {
  font-size: 13px;
}
.choices label,
th,
td {
  overflow-wrap: anywhere;
}
.chosen {
  background: color-mix(in srgb, var(--lab-primary) 6%, var(--lab-surface));
}
.chart-head {
  margin: 20px 0 9px;
}
.scroll-tools {
  display: flex;
  gap: 5px;
}
.scroll-tools button {
  border: 1px solid var(--lab-border);
  border-radius: 4px;
  font-size: 16px;
}
.scroll-area {
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--lab-border);
  border-radius: 8px;
  scrollbar-color: var(--lab-muted) var(--lab-background);
}
table {
  width: 100%;
  font-size: 14px;
  border-spacing: 0;
  table-layout: fixed;
  font-variant-numeric: tabular-nums;
}
.axis-col {
  width: var(--axis-width);
}
td,
th {
  text-align: center;
  padding: 8px 10px;
  border-bottom: 1px solid var(--lab-border);
}
tr > :first-child {
  position: sticky;
  left: 0;
  z-index: 1;
  text-align: left;
  background: var(--lab-surface);
  border-right: 1px solid var(--lab-border);
}
thead th,
.section-row > * {
  background: var(--lab-background);
}
thead th:first-child,
.section-row th:first-child {
  background: var(--lab-background);
}
th {
  color: var(--lab-text);
  font-weight: 500;
}
thead strong {
  font-size: 15px;
  color: var(--lab-text);
}
.total b {
  font-size: 18px;
}
.plot-row > * {
  padding: 7px 0 12px;
}
.scale,
.plot {
  height: 112px;
}
.scale {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  align-items: end;
  padding-right: 10px;
  color: var(--lab-muted);
  font-size: 12px;
}
.plot {
  display: grid;
  place-items: center;
  background: repeating-linear-gradient(to top, var(--lab-border) 0 1px, transparent 1px 50%);
  border-top: 1px solid var(--lab-border);
}
.bar {
  display: flex;
  flex-direction: column-reverse;
  width: 50%;
  max-width: 130px;
  height: 100%;
  background: repeating-linear-gradient(135deg, var(--lab-background) 0 4px, var(--lab-border) 4px 5px);
}
.swatch {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 2px;
  margin-right: 7px;
}
.share {
  margin-left: 10px;
  font-size: 13px;
}
.section-row td {
  text-align: left;
  color: var(--lab-muted);
}
.note {
  margin: 7px 0;
}
@media (max-width: 650px) {
  .stages {
    --axis-width: 108px;
  }
  td,
  th {
    padding: 7px;
  }
  .choices {
    max-height: 138px;
  }
}
</style>
