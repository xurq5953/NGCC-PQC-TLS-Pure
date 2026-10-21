<script setup lang="ts">
import { computed } from 'vue';
import type { ExperimentResultEntry } from '@/service/pqc/generated/contracts';
import { resultHeatmap, resultMetric } from '@/service/pqc/result-analysis';
import type { ResultMetric } from '@/service/pqc/result-analysis';
import { RESULT_COPY } from './result-copy';

defineOptions({ name: 'PqcExperimentHeatmap' });

const props = defineProps<{
  scope: ExperimentResultEntry[];
  observations: ExperimentResultEntry[];
  metric: ResultMetric;
  unit: string;
  locale: string;
  labels: boolean;
  colors: boolean;
}>();
const emit = defineEmits<{ select: [id: string] }>();
const copy = computed(() => (props.locale.startsWith('en') ? RESULT_COPY.en : RESULT_COPY.zh));
const matrix = computed(() => resultHeatmap(props.scope, props.observations));
const range = computed(() => {
  const values = props.observations
    .map(entry => resultMetric(entry, props.metric))
    .filter((value): value is number => value !== null);
  return values.length ? { min: Math.min(...values), max: Math.max(...values) } : null;
});

function number(value: number): string {
  return value.toLocaleString(props.locale, { maximumFractionDigits: value < 1 ? 6 : 3 });
}
function cellLabel(entry: ExperimentResultEntry): string {
  const selection = entry.signature.selection;
  return `#${entry.ordinal} · ${selection.algorithm_id} / ${selection.parameter_set_id} / ${selection.implementation_id} · ${copy.value.actual}: ${entry.signature.capability.actual_implementation ?? '—'} · ${entry.key_establishment.label} · ${copy.value.metricLabels[props.metric]}: ${number(resultMetric(entry, props.metric)!)} ${props.unit}`;
}
function cellStyle(entry: ExperimentResultEntry): Record<string, string> {
  if (!props.colors || !range.value) return { backgroundColor: '#f0f4fa', color: '#172b4d' };
  const { min, max } = range.value;
  const ratio = max === min ? 0.5 : (resultMetric(entry, props.metric)! - min) / (max - min);
  const start = [239, 245, 255];
  const end = [36, 85, 219];
  const color = start.map((channel, index) => Math.round(channel + (end[index] - channel) * ratio));
  return { backgroundColor: `rgb(${color.join(',')})`, color: ratio > 0.62 ? '#fff' : '#172b4d' };
}
</script>

<template>
  <div class="heatmap" data-testid="pqc-result-heatmap">
    <div class="heatmap-heading">
      <span>{{ copy.signature }} × {{ copy.tls }}</span>
      <div
        v-if="range"
        class="heatmap-range"
        :aria-label="`${copy.colorRange}: ${number(range.min)}–${number(range.max)} ${unit}`"
      >
        <span>{{ number(range.min) }}</span>
        <i v-if="colors" class="range-gradient" aria-hidden="true" />
        <span v-else class="range-divider">—</span>
        <span>{{ number(range.max) }} {{ unit }}</span>
      </div>
    </div>
    <div class="matrix-scroll" tabindex="0" :aria-label="copy.matrixScroll">
      <table class="matrix-table" :style="{ minWidth: `${164 + matrix.columns.length * 124}px` }">
        <caption class="visually-hidden">{{ copy.metricLabels[metric] }} · {{ copy.singleRun }}</caption>
        <thead>
          <tr>
            <th scope="col" class="matrix-corner">{{ copy.signature }}</th>
            <th
              v-for="column in matrix.columns"
              :key="column.key"
              scope="col"
              :title="`${column.label} · ${column.key}`"
            >
              <strong>{{ column.label }}</strong>
              <small v-if="column.group !== column.label">{{ column.group }}</small>
              <small v-if="matrix.columns.some(other => other.key !== column.key && other.label === column.label)">
                {{ column.key }}
              </small>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in matrix.rows" :key="row.key">
            <th scope="row" :title="`${row.algorithm} / ${row.parameterSet} / ${row.implementation}`">
              <strong>{{ row.parameterSet }}</strong>
              <small v-if="!row.parameterSet.toLowerCase().startsWith(row.algorithm.toLowerCase())">
                {{ row.algorithm }}
              </small>
              <small>{{ row.implementation }}</small>
            </th>
            <td v-for="(runs, index) in row.cells" :key="matrix.columns[index].key">
              <div v-if="runs.length" class="cell-runs">
                <button
                  v-for="entry in runs"
                  :key="entry.case_id"
                  type="button"
                  class="heatmap-cell"
                  :style="cellStyle(entry)"
                  :title="cellLabel(entry)"
                  :aria-label="cellLabel(entry)"
                  :data-case-id="entry.case_id"
                  @click="emit('select', entry.case_id)"
                >
                  <span v-if="labels" class="cell-value">{{ number(resultMetric(entry, metric)!) }}</span>
                  <span class="cell-ordinal">#{{ entry.ordinal }}</span>
                </button>
              </div>
              <span v-else class="cell-missing" :title="copy.matrixMissing" :aria-label="copy.matrixMissing">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="heatmap-footnote">
      <span>{{ copy.matrixMissingHint }}</span>
      <span>↔ {{ copy.matrixScroll }}</span>
    </div>
    <p v-if="matrix.hasDuplicates" class="duplicate-note">{{ copy.independentRuns }}</p>
  </div>
</template>

<style scoped>
.heatmap {
  min-width: 0;
  margin: 7px 0 16px;
}
.heatmap-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 12px;
  font-size: 10px;
  color: #70819a;
}
.heatmap-range {
  display: flex;
  align-items: center;
  gap: 9px;
  font-variant-numeric: tabular-nums;
  color: #465b7a;
}
.range-gradient {
  width: 104px;
  height: 8px;
  border: 1px solid #dce6f6;
  border-radius: 3px;
  background: linear-gradient(90deg, #eff5ff, #2455db);
}
.range-divider {
  color: #a3b1c7;
}
.matrix-scroll {
  overflow: auto;
  max-height: 640px;
  border: 1px solid #e3eaf2;
  border-radius: 8px;
  scrollbar-width: thin;
  scrollbar-color: #bdcce4 #f3f6fb;
}
.matrix-scroll:focus-visible {
  outline: 2px solid #2455db;
  outline-offset: 3px;
}
.matrix-scroll::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}
.matrix-scroll::-webkit-scrollbar-thumb {
  background: #bdcce4;
  border-radius: 6px;
}
.matrix-scroll::-webkit-scrollbar-track {
  background: #f3f6fb;
}
.matrix-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  font-size: 11px;
}
.matrix-table th {
  text-align: left;
  font-weight: 400;
}
.matrix-table th strong {
  display: block;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.matrix-table th small {
  display: block;
  margin-top: 3px;
  font-size: 9px;
  color: #70819a;
  overflow-wrap: anywhere;
}
.matrix-table thead th {
  position: sticky;
  top: 0;
  z-index: 2;
  padding: 13px 12px;
  background: #f6f8fc;
  border-bottom: 1px solid #e3eaf2;
  text-align: center;
  color: #465b7a;
}
.matrix-table .matrix-corner {
  width: 164px;
  text-align: left;
  left: 0;
  z-index: 3;
}
.matrix-table tbody th {
  position: sticky;
  left: 0;
  z-index: 1;
  background: #fff;
  padding: 10px 12px;
  border-right: 1px solid #e3eaf2;
  border-bottom: 1px solid #edf1f6;
}
.matrix-table td {
  padding: 3px;
  border-bottom: 1px solid #edf1f6;
}
.matrix-table tbody tr:last-child th,
.matrix-table tbody tr:last-child td {
  border-bottom: 0;
}
.cell-runs {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.heatmap-cell {
  width: 100%;
  min-height: 44px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border: 1px solid transparent;
  border-radius: 3px;
  padding: 8px 6px;
  cursor: pointer;
  font: inherit;
  font-variant-numeric: tabular-nums;
  transition: box-shadow 0.15s;
}
.heatmap-cell:hover {
  box-shadow: inset 0 0 0 2px #172b4d80;
}
.heatmap-cell:focus-visible {
  outline: 2px solid #172b4d;
  outline-offset: -3px;
}
.cell-value {
  font-size: 13px;
  font-weight: 600;
}
.cell-ordinal {
  opacity: 0.75;
  font-size: 9px;
}
.cell-missing {
  display: flex;
  min-height: 44px;
  align-items: center;
  justify-content: center;
  color: #a3b1c7;
  background: #fafbfd;
  border: 1px dashed #e3eaf2;
  border-radius: 3px;
}
.heatmap-footnote {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  color: #70819a;
  font-size: 10px;
  line-height: 1.6;
  margin-top: 10px;
}
.duplicate-note {
  font-size: 10px;
  color: #70819a;
  line-height: 1.7;
  margin: 8px 0 0;
}
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
}
@media (max-width: 600px) {
  .matrix-table .matrix-corner {
    width: 140px;
  }
  .matrix-table tbody th,
  .matrix-table thead th {
    padding: 10px;
  }
  .heatmap-range {
    gap: 6px;
  }
  .range-gradient {
    width: 75px;
  }
}
</style>
