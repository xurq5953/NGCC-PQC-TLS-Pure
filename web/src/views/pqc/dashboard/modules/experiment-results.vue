<script setup lang="ts">
import { computed, h, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { NButton, NTag } from 'naive-ui';
import type { DataTableColumns } from 'naive-ui';
import type { ExperimentResultEntry } from '@/service/pqc/generated/contracts';
import { fetchExperimentResults } from '@/service/pqc/api';
import { signatureKey, usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';
import { comparisonLabel } from '@/service/pqc/experiment-comparison';
import {
  RESULT_COLORS,
  collectResultPages,
  isChartResult,
  orderedResults,
  resultConditionKey,
  resultCsv,
  resultDatasetKey,
  resultMetric,
  resultMetricReason
} from '@/service/pqc/result-analysis';
import type { ResultMetric, ResultOrder } from '@/service/pqc/result-analysis';
import ExperimentChart from './experiment-chart.vue';
import ExperimentHeatmap from './experiment-heatmap.vue';
import { RESULT_COPY } from './result-copy';

defineOptions({ name: 'PqcExperimentResults' });
withDefaults(defineProps<{ readOnly?: boolean }>(), { readOnly: false });

const emit = defineEmits<{ openRun: [id: string]; openGroup: [id: string]; reuse: []; create: [] }>();
const store = usePqcExperimentStore();
const { locale } = useI18n();
const copy = computed(() => (locale.value.startsWith('en') ? RESULT_COPY.en : RESULT_COPY.zh));
const allRows = ref<ExperimentResultEntry[]>([]);
const loading = ref(false);
const readError = ref<string | null>(null);
const loadedCount = ref(0);
const loadedGroupId = ref<string | null>(null);
const activeTab = ref('chart');
const chartMode = ref<'heatmap' | 'bar'>('heatmap');
const heatmapLabels = ref(true);
const heatmapColors = ref(true);
const metric = ref<ResultMetric>('batch');
const order = ref<ResultOrder>('ordinal');
const datasetFilter = ref<string | null>(null);
const scenarioFilter = ref<string | null>(null);
const signatureFilter = ref<string[]>([]);
const tlsFilter = ref<string[]>([]);
const stateFilter = ref<string | null>(null);
const conditionFilter = ref<string | null>(null);
const logarithmic = ref(false);
const detailId = ref<string | null>(null);
let readScope: AbortController | null = null;
let reloadQueued = false;
let active = true;
const terminal = new Set([
  'COMPLETED',
  'COMPLETED_WITH_REJECTIONS',
  'FAILED',
  'PARTIAL_FAILED',
  'CANCELLED',
  'PARTIAL_CANCELLED'
]);

const hasGroup = computed(() => store.group?.experiment_id === store.selectedExperimentId && store.group !== null);
const unit = computed(() => (metric.value === 'throughput' ? copy.value.throughputUnit : 'ms'));
const metricOptions = computed(() =>
  (['batch', 'throughput', 'sign', 'verify', 'tls'] as ResultMetric[]).map(value => ({
    value,
    label: `${copy.value.metricLabels[value]} · ${value === 'throughput' ? copy.value.throughputUnit : 'ms'}`
  }))
);
const orderOptions = computed(() => [
  { value: 'ordinal', label: copy.value.ordinal },
  { value: 'ascending', label: copy.value.ascending },
  { value: 'descending', label: copy.value.descending }
]);
const datasetOptions = computed(() => [
  ...new Map(
    allRows.value.map(row => [
      resultDatasetKey(row),
      {
        value: resultDatasetKey(row),
        label: `${row.dataset.display_name} · ${row.dataset.item_count} · ${row.dataset.dataset_digest?.slice(0, 6) ?? row.dataset.dataset_id.slice(0, 6)}`
      }
    ])
  ).values()
]);
const scenarioOptions = computed(() =>
  [...new Set(allRows.value.map(row => row.scenario))].map(value => ({
    value,
    label: value === 'normal' ? copy.value.normal : `${copy.value.legacyScenario} · ${value}`
  }))
);
const signatureOptions = computed(() => [
  ...new Map(
    allRows.value.map(row => [
      signatureKey(row.signature.selection),
      {
        value: signatureKey(row.signature.selection),
        label: signatureKey(row.signature.selection)
      }
    ])
  ).values()
]);
const tlsOptions = computed(() => [
  ...new Map(
    allRows.value.map(row => [
      row.key_establishment.key_establishment_id,
      {
        value: row.key_establishment.key_establishment_id,
        label: row.key_establishment.label
      }
    ])
  ).values()
]);
const stateOptions = computed(() =>
  [...new Set(allRows.value.map(row => row.run_state ?? row.phase))].map(value => ({ value, label: stateLabel(value) }))
);
const filteredRows = computed(() =>
  allRows.value.filter(
    row =>
      (datasetFilter.value === null || resultDatasetKey(row) === datasetFilter.value) &&
      (scenarioFilter.value === null || row.scenario === scenarioFilter.value) &&
      (!signatureFilter.value.length || signatureFilter.value.includes(signatureKey(row.signature.selection))) &&
      (!tlsFilter.value.length || tlsFilter.value.includes(row.key_establishment.key_establishment_id)) &&
      (stateFilter.value === null || (row.run_state ?? row.phase) === stateFilter.value)
  )
);
const conditions = computed(() =>
  [...new Map(filteredRows.value.filter(isChartResult).map(row => [resultConditionKey(row), row])).entries()]
    .filter((entry): entry is [string, ExperimentResultEntry] => entry[0] !== null)
    .map(([value, row], index) => ({
      value,
      label: `${copy.value.contextLabel} ${index + 1} · ${row.result!.environment_digest.slice(0, 8)}`
    }))
);
const eligibleRows = computed(() =>
  filteredRows.value.filter(
    row =>
      isChartResult(row) &&
      resultMetric(row, metric.value) !== null &&
      resultConditionKey(row) === conditionFilter.value
  )
);
const chartRows = computed(() =>
  orderedResults(eligibleRows.value, metric.value, order.value).map(row => ({
    id: row.case_id,
    ordinal: row.ordinal,
    signature: `${row.signature.selection.algorithm_id} / ${row.signature.selection.parameter_set_id}`,
    parameterSet: row.signature.selection.parameter_set_id,
    implementation: row.signature.capability.actual_implementation ?? row.signature.selection.implementation_id,
    tls: row.key_establishment.label,
    value: resultMetric(row, metric.value)!,
    color: tlsColor(row.key_establishment.key_establishment_id)
  }))
);
const chartLegend = computed(() =>
  tlsOptions.value.filter(option =>
    eligibleRows.value.some(row => row.key_establishment.key_establishment_id === option.value)
  )
);
const logAllowed = computed(() => chartRows.value.length > 0 && chartRows.value.every(row => row.value > 0));
const baseline = computed(() => eligibleRows.value[0]);
const detail = computed(() => allRows.value.find(row => row.case_id === detailId.value) ?? null);
const detailVisible = computed({
  get: () => detail.value !== null,
  set: value => {
    if (!value) detailId.value = null;
  }
});
const detailReasons = computed(() => {
  if (!detail.value) return '—';
  const row = detail.value;
  return (
    [
      ...new Set(
        [
          row.materialization_error?.message,
          row.result?.error?.message,
          row.result_reason_code,
          row.observations_reason_code,
          row.result?.throughput_reason_code,
          ...Object.values(row.result?.timings.reason_codes ?? {})
        ].filter(Boolean)
      )
    ].join(' · ') || '—'
  );
});
const detailRaw = computed(() =>
  detail.value
    ? JSON.stringify(
        {
          case_id: detail.value.case_id,
          planned_run_id: detail.value.planned_run_id,
          dataset: detail.value.dataset,
          signature: detail.value.signature,
          key_establishment: detail.value.key_establishment,
          config: detail.value.result?.config ?? null,
          build_ids: detail.value.result?.build_ids ?? null,
          timings: detail.value.result?.timings ?? null
        },
        null,
        2
      )
    : ''
);

function stateLabel(value: string): string {
  return (copy.value.states as Record<string, string>)[value] ?? value;
}
function stateType(value: string): 'success' | 'error' | 'warning' | 'info' | 'default' {
  if (value === 'COMPLETED') return 'success';
  if (value.includes('FAILED') || value === 'BLOCKED') return 'error';
  if (value.includes('REJECTION') || value.includes('RECOVERY')) return 'warning';
  if (value.includes('CANCEL')) return 'default';
  return 'info';
}
function number(value: number | null | undefined): string {
  return value == null
    ? copy.value.unavailable
    : value.toLocaleString(locale.value, { maximumFractionDigits: value < 1 ? 6 : 3 });
}
function date(value: string): string {
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime())
    ? value
    : timestamp.toLocaleString(locale.value, {
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
      });
}
function tlsColor(id: string): string {
  const index = tlsOptions.value.findIndex(item => item.value === id);
  return RESULT_COLORS[Math.max(0, index) % RESULT_COLORS.length];
}
function resetFilters(): void {
  datasetFilter.value = datasetOptions.value[0]?.value ?? null;
  scenarioFilter.value =
    scenarioOptions.value.find(item => item.value === 'normal')?.value ?? scenarioOptions.value[0]?.value ?? null;
  signatureFilter.value = [];
  tlsFilter.value = [];
  stateFilter.value = null;
}
async function loadRows(): Promise<void> {
  const id = store.selectedExperimentId;
  // A slow complete-group read must survive the store's five-second polling.
  // Queue the latest snapshot so a final terminal update is never lost either.
  if (active && id && loading.value && loadedGroupId.value === id && readScope && !readScope.signal.aborted) {
    reloadQueued = true;
    return;
  }
  readScope?.abort();
  reloadQueued = false;
  if (loadedGroupId.value !== id) {
    allRows.value = [];
    detailId.value = null;
    datasetFilter.value = null;
    scenarioFilter.value = null;
    signatureFilter.value = [];
    tlsFilter.value = [];
    stateFilter.value = null;
    loadedGroupId.value = id;
  }
  const seed = store.results;
  readError.value = null;
  loadedCount.value = 0;
  loading.value = false;
  if (!active || !id || !seed || store.group?.experiment_id !== id) return;
  const scope = new AbortController();
  readScope = scope;
  loading.value = true;
  try {
    const rows = await collectResultPages(
      seed,
      page => fetchExperimentResults(id, page, { signal: scope.signal }),
      scope.signal,
      count => {
        if (readScope === scope) loadedCount.value = count;
      }
    );
    if (scope.signal.aborted || store.selectedExperimentId !== id) return;
    allRows.value = rows;
    if (!datasetOptions.value.some(item => item.value === datasetFilter.value))
      datasetFilter.value = datasetOptions.value[0]?.value ?? null;
    if (!scenarioOptions.value.some(item => item.value === scenarioFilter.value))
      scenarioFilter.value =
        scenarioOptions.value.find(item => item.value === 'normal')?.value ?? scenarioOptions.value[0]?.value ?? null;
  } catch (error) {
    if (scope.signal.aborted || store.selectedExperimentId !== id) return;
    allRows.value = [];
    readError.value = error instanceof Error ? error.message : String(error);
  } finally {
    if (readScope === scope) {
      loading.value = false;
      if (reloadQueued && active) {
        reloadQueued = false;
        void loadRows();
      }
    }
  }
}
async function reuse(): Promise<void> {
  await store.reuse();
  emit('reuse');
}
function openRun(row: ExperimentResultEntry): void {
  if (!row.run_materialized) return;
  store.selectedChildRunId = row.planned_run_id;
  detailId.value = null;
  emit('openRun', row.planned_run_id);
}
function exportCsv(): void {
  if (!filteredRows.value.length) return;
  const url = URL.createObjectURL(new Blob([resultCsv(filteredRows.value)], { type: 'text/csv;charset=utf-8' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `pqc-results-${store.selectedExperimentId ?? 'selection'}.csv`;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const columns = computed<DataTableColumns<ExperimentResultEntry>>(() => [
  { title: '#', key: 'ordinal', width: 52, sorter: 'default' },
  {
    title: copy.value.signature,
    key: 'signature',
    minWidth: 210,
    render: row =>
      h('div', { class: 'result-cell' }, [
        h('strong', `${row.signature.selection.algorithm_id} / ${row.signature.selection.parameter_set_id}`),
        h(
          'small',
          `${row.signature.selection.implementation_id} → ${row.signature.capability.actual_implementation ?? '—'}`
        )
      ])
  },
  {
    title: copy.value.tls,
    key: 'tls',
    minWidth: 170,
    render: row =>
      h('div', { class: 'result-cell' }, [
        h('span', row.key_establishment.label),
        h('small', row.observed_groups?.join(' / ') ?? copy.value.unavailable)
      ])
  },
  {
    title: copy.value.state,
    key: 'state',
    width: 136,
    render: row =>
      h(
        NTag,
        { size: 'small', bordered: false, type: stateType(row.run_state ?? row.phase) },
        { default: () => stateLabel(row.run_state ?? row.phase) }
      )
  },
  {
    title: `${copy.value.metricLabels[metric.value]} (${unit.value})`,
    key: 'metric',
    width: 168,
    sorter: (a, b) => {
      const left = resultMetric(a, metric.value);
      const right = resultMetric(b, metric.value);
      if (left === null) return right === null ? 0 : 1;
      return right === null ? -1 : left - right;
    },
    render: row =>
      h(
        'span',
        { class: 'result-number', title: resultMetricReason(row, metric.value) ?? undefined },
        number(resultMetric(row, metric.value))
      )
  },
  {
    title: copy.value.accepted,
    key: 'accepted',
    width: 110,
    render: row => (row.counts ? `${row.counts.accepted} / ${row.counts.total}` : '—')
  },
  {
    title: copy.value.actions,
    key: 'actions',
    width: 145,
    fixed: 'right',
    render: row =>
      h('div', { class: 'result-actions' }, [
        h(
          NButton,
          {
            size: 'tiny',
            quaternary: true,
            onClick: () => {
              detailId.value = row.case_id;
            }
          },
          { default: () => copy.value.inspect }
        ),
        h(
          NButton,
          {
            size: 'tiny',
            text: true,
            type: 'primary',
            disabled: !row.run_materialized,
            'data-testid': 'pqc-group-open-run',
            'data-run-id': row.planned_run_id,
            title: row.run_materialized ? copy.value.openRun : copy.value.notMaterialized,
            onClick: () => openRun(row)
          },
          { default: () => copy.value.openRun }
        )
      ])
  }
]);

watch(
  () => [store.selectedExperimentId, store.results],
  () => {
    void loadRows();
  },
  { immediate: true }
);
watch(
  conditions,
  value => {
    if (!value.some(item => item.value === conditionFilter.value)) conditionFilter.value = value[0]?.value ?? null;
  },
  { immediate: true, flush: 'sync' }
);
watch(logAllowed, value => {
  if (!value) logarithmic.value = false;
});
onDeactivated(() => {
  active = false;
  readScope?.abort();
});
onActivated(() => {
  if (!active) {
    active = true;
    void loadRows();
  }
});
onBeforeUnmount(() => {
  active = false;
  readScope?.abort();
});
</script>

<template>
  <section class="result-explorer" data-testid="pqc-experiment-results">
    <header class="result-heading">
      <div>
        <div class="eyebrow">RESULTS EXPLORER</div>
        <h2>{{ copy.title }}</h2>
        <p>{{ copy.intro }}</p>
      </div>
      <div v-if="hasGroup" class="heading-actions">
        <NButton size="small" :loading="store.groupLoading || loading" @click="store.refreshGroup()">
          {{ copy.refresh }}
        </NButton>
        <NButton size="small" :disabled="store.submitting" @click="reuse">{{ copy.reuse }}</NButton>
        <NPopconfirm
          v-if="!readOnly && store.group && !terminal.has(store.group.status)"
          :positive-text="copy.confirm"
          :negative-text="copy.back"
          @positive-click="store.cancelGroup()"
        >
          <template #trigger>
            <NButton
              size="small"
              :loading="store.cancelLoading"
              :disabled="!!store.group.cancel_requested_at"
              tertiary
              type="warning"
            >
              {{ copy.cancel }}
            </NButton>
          </template>
          <strong>{{ copy.cancelTitle }}</strong>
          <p>{{ copy.cancelHint }}</p>
        </NPopconfirm>
      </div>
    </header>
    <NAlert v-if="store.groupError" type="error" class="result-alert">{{ store.groupError }}</NAlert>

    <div class="result-layout">
      <aside class="result-sidebar">
        <section class="sidebar-section">
          <div class="sidebar-heading">
            <h3>{{ copy.history }}</h3>
            <NButton size="tiny" quaternary :title="copy.refreshHistory" @click="store.loadHistory()">↻</NButton>
          </div>
          <div class="history-list">
            <button
              v-for="item in store.history"
              :key="item.experiment_id"
              type="button"
              class="history-item"
              :class="{ selected: item.experiment_id === store.selectedExperimentId }"
              :aria-pressed="item.experiment_id === store.selectedExperimentId"
              :title="item.experiment_id"
              @click="emit('openGroup', item.experiment_id)"
            >
              <span class="history-date">{{ date(item.created_at) }}</span>
              <span class="history-count">{{ item.case_count }} {{ copy.combinations }}</span>
              <span class="history-id">{{ item.experiment_id.slice(0, 8) }}</span>
              <span class="history-state" :class="stateType(item.status)">{{ stateLabel(item.status) }}</span>
            </button>
            <p v-if="!store.history.length" class="sidebar-empty">{{ copy.historyEmpty }}</p>
          </div>
          <div v-if="store.historyTotal > 20" class="history-pagination">
            <NPagination
              size="small"
              simple
              :page="store.historyPage"
              :page-size="20"
              :item-count="store.historyTotal"
              @update:page="store.loadHistory"
            />
          </div>
          <span class="sidebar-total">{{ store.historyTotal }} {{ copy.groups }}</span>
        </section>
        <section v-if="hasGroup" class="sidebar-section filter-section">
          <div class="sidebar-heading">
            <h3>{{ copy.filters }}</h3>
            <NButton size="tiny" quaternary @click="resetFilters">{{ copy.reset }}</NButton>
          </div>
          <label class="filter-field">
            <span>{{ copy.dataset }}</span>
            <NSelect v-model:value="datasetFilter" size="small" :options="datasetOptions" :loading="loading" />
          </label>
          <label v-if="scenarioOptions.length > 1" class="filter-field">
            <span>{{ copy.scenario }}</span>
            <NSelect v-model:value="scenarioFilter" size="small" :options="scenarioOptions" />
          </label>
          <label class="filter-field">
            <span>{{ copy.signature }}</span>
            <NSelect
              v-model:value="signatureFilter"
              size="small"
              multiple
              clearable
              filterable
              :options="signatureOptions"
              :placeholder="copy.allSignatures"
            />
          </label>
          <label class="filter-field">
            <span>{{ copy.tls }}</span>
            <NSelect
              v-model:value="tlsFilter"
              size="small"
              multiple
              clearable
              :options="tlsOptions"
              :placeholder="copy.allTls"
            />
          </label>
          <label class="filter-field">
            <span>{{ copy.state }}</span>
            <NSelect
              v-model:value="stateFilter"
              size="small"
              clearable
              :options="stateOptions"
              :placeholder="copy.all"
            />
          </label>
          <p class="scope-counter">
            {{ copy.loaded }}
            <b>{{ loading ? loadedCount : allRows.length }}</b>
            / {{ store.group?.case_count ?? 0 }}
          </p>
        </section>
      </aside>

      <main class="result-main">
        <template v-if="hasGroup && store.group">
          <div class="group-heading">
            <div class="group-identity">
              <span>{{ copy.group }}</span>
              <strong>{{ store.group.experiment_id.slice(0, 8) }}</strong>
              <small>{{ date(store.group.created_at) }}</small>
            </div>
            <NTag size="small" :type="stateType(store.group.status)" :bordered="false" data-testid="pqc-group-status">
              {{ stateLabel(store.group.status) }}
            </NTag>
          </div>
          <div class="summary-strip">
            <div>
              <span>{{ copy.total }}</span>
              <strong>{{ store.group.case_count }}</strong>
            </div>
            <div>
              <span>{{ copy.completed }}</span>
              <strong class="success-text">{{ store.group.completed_count }}</strong>
            </div>
            <div>
              <span>{{ copy.executing }}</span>
              <strong>
                {{ store.group.active_count }}
                <small>/ {{ store.group.pending_count }}</small>
              </strong>
            </div>
            <div>
              <span>{{ copy.exceptions }}</span>
              <strong :class="{ 'warning-text': store.group.failed_count + store.group.recovery_required_count > 0 }">
                {{ store.group.failed_count }}
                <small>/ {{ store.group.recovery_required_count }}</small>
              </strong>
            </div>
          </div>
          <div v-if="store.group.rejected_run_count || store.group.cancelled_count" class="extra-counts">
            <span>{{ copy.rejected }} {{ store.group.rejected_run_count }}</span>
            <span>{{ copy.cancelled }} {{ store.group.cancelled_count }}</span>
          </div>
          <NAlert v-if="readError" type="error" class="result-alert" :title="copy.loadFailed">{{ readError }}</NAlert>
          <section class="analysis-panel">
            <div class="analysis-topline">
              <div class="view-tabs" role="tablist">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="activeTab === 'chart'"
                  :class="{ active: activeTab === 'chart' }"
                  @click="activeTab = 'chart'"
                >
                  {{ copy.charts }}
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="activeTab === 'data'"
                  :class="{ active: activeTab === 'data' }"
                  @click="activeTab = 'data'"
                >
                  {{ copy.details }}
                  <span>{{ filteredRows.length }}</span>
                </button>
              </div>
              <NButton
                size="small"
                quaternary
                :disabled="!filteredRows.length || loading"
                :title="copy.exportHint"
                @click="exportCsv"
              >
                ↓ {{ copy.export }}
              </NButton>
            </div>
            <div v-if="activeTab === 'chart'" class="chart-presentation">
              <div class="chart-modes" :aria-label="copy.charts">
                <button
                  type="button"
                  :class="{ selected: chartMode === 'heatmap' }"
                  :aria-pressed="chartMode === 'heatmap'"
                  data-testid="pqc-result-heatmap-mode"
                  @click="chartMode = 'heatmap'"
                >
                  {{ copy.heatmap }}
                </button>
                <button
                  type="button"
                  :class="{ selected: chartMode === 'bar' }"
                  :aria-pressed="chartMode === 'bar'"
                  data-testid="pqc-result-bar-mode"
                  @click="chartMode = 'bar'"
                >
                  {{ copy.bars }}
                </button>
              </div>
              <div v-if="chartMode === 'heatmap'" class="heatmap-options">
                <NCheckbox v-model:checked="heatmapColors" size="small" data-testid="pqc-heatmap-colors">
                  {{ copy.showColors }}
                </NCheckbox>
                <NCheckbox v-model:checked="heatmapLabels" size="small" data-testid="pqc-heatmap-labels">
                  {{ copy.showLabels }}
                </NCheckbox>
              </div>
            </div>
            <div class="chart-controls">
              <label class="metric-control">
                <span>{{ copy.metric }}</span>
                <NSelect v-model:value="metric" size="small" :options="metricOptions" data-testid="pqc-result-metric" />
              </label>
              <label v-if="activeTab === 'chart' && chartMode === 'bar'" class="order-control">
                <span>{{ copy.order }}</span>
                <NSelect v-model:value="order" size="small" :options="orderOptions" />
              </label>
              <label
                v-if="activeTab === 'chart' && chartMode === 'bar'"
                class="scale-control"
                :title="logAllowed ? undefined : copy.logUnavailable"
              >
                <span>{{ copy.scale }}</span>
                <NSwitch v-model:value="logarithmic" size="small" :disabled="!logAllowed" />
                <small>{{ logarithmic ? copy.logarithmic : copy.linear }}</small>
              </label>
            </div>
            <div v-if="conditions.length > 1 && activeTab === 'chart'" class="condition-control">
              <span>{{ copy.context }}</span>
              <NSelect v-model:value="conditionFilter" size="small" :options="conditions" />
              <small>{{ copy.contextNote }}</small>
            </div>
            <div class="metric-description">
              <span class="metric-dot" />
              {{ copy.metricNotes[metric] }}
            </div>
            <NSpin :show="loading" :description="copy.loading">
              <div v-if="activeTab === 'chart'" class="chart-view" role="tabpanel">
                <div class="chart-meta">
                  <strong>{{ chartRows.length }} {{ copy.measured }}</strong>
                  <span>{{ filteredRows.length }} {{ copy.filtered }}</span>
                  <span v-if="chartMode === 'bar' && chartRows.length > 10" class="scroll-hint">
                    ↕ {{ copy.scrollHint }}
                  </span>
                </div>
                <div v-if="chartMode === 'bar' && chartLegend.length" class="chart-legend">
                  <span v-for="item in chartLegend" :key="item.value">
                    <i :style="{ background: tlsColor(item.value) }" />
                    {{ item.label }}
                  </span>
                </div>
                <ExperimentHeatmap
                  v-if="chartMode === 'heatmap' && filteredRows.length"
                  :scope="filteredRows"
                  :observations="eligibleRows"
                  :metric="metric"
                  :unit="unit"
                  :locale="locale"
                  :labels="heatmapLabels"
                  :colors="heatmapColors"
                  @select="id => (detailId = id)"
                />
                <ExperimentChart
                  v-else-if="chartMode === 'bar' && chartRows.length"
                  :rows="chartRows"
                  :metric="copy.metricLabels[metric]"
                  :unit="unit"
                  :logarithmic="logarithmic && logAllowed"
                  :description="`${copy.metricLabels[metric]} · ${copy.singleRun}`"
                  :locale="locale"
                  @select="id => (detailId = id)"
                />
                <div v-else class="chart-empty">
                  <NEmpty :description="copy.chartEmpty" />
                  <p>{{ copy.chartEmptyHint }}</p>
                </div>
                <div class="chart-caption">
                  <span>{{ copy.singleRun }}</span>
                  <span v-if="chartRows.length">
                    {{ chartMode === 'heatmap' ? copy.matrixClickHint : copy.clickHint }}
                  </span>
                </div>
                <p v-if="filteredRows.length > chartRows.length" class="excluded-note">
                  {{ filteredRows.length - chartRows.length }} {{ copy.excluded }}
                </p>
              </div>
              <div v-else class="table-view" role="tabpanel">
                <NDataTable
                  size="small"
                  :columns="columns"
                  :data="filteredRows"
                  :row-key="(row: ExperimentResultEntry) => row.case_id"
                  :scroll-x="991"
                  :pagination="{ pageSize: 12, showSizePicker: true, pageSizes: [12, 24, 50] }"
                  data-testid="pqc-result-table"
                />
                <p class="table-caption">{{ copy.singleRun }}</p>
              </div>
            </NSpin>
          </section>
        </template>
        <div v-else-if="store.groupLoading" class="results-empty" aria-live="polite">
          <NSpin size="large" />
          <p>{{ copy.loading }}</p>
        </div>
        <div v-else class="results-empty">
          <div class="empty-chart-symbol">
            <i />
            <i />
            <i />
            <i />
          </div>
          <h3>{{ copy.choose }}</h3>
          <p>{{ copy.chooseHint }}</p>
          <NButton type="primary" @click="emit('create')">{{ copy.newExperiment }}</NButton>
        </div>
      </main>
    </div>

    <NDrawer v-model:show="detailVisible" :width="680" style="max-width: 100vw">
      <NDrawerContent :title="copy.evidence" closable>
        <template v-if="detail">
          <div class="evidence-heading">
            <strong>#{{ detail.ordinal }} · {{ signatureKey(detail.signature.selection) }}</strong>
            <NTag :type="stateType(detail.run_state ?? detail.phase)" size="small">
              {{ stateLabel(detail.run_state ?? detail.phase) }}
            </NTag>
          </div>
          <NAlert type="info" :bordered="false" class="result-alert" :title="copy.comparison">
            <template v-if="baseline">
              {{ copy.baseline }} #{{ baseline.ordinal }} · {{ comparisonLabel(baseline, detail) }}
            </template>
            <template v-else>{{ copy.noBaseline }}</template>
          </NAlert>
          <NDescriptions bordered :column="1" label-placement="left" size="small" class="evidence-fields">
            <NDescriptionsItem :label="copy.dataset">
              {{ detail.dataset.display_name }} · {{ detail.dataset.item_count }}
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.security">
              {{ detail.signature.security_classification.label }}
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.requested">
              {{ detail.signature.capability.requested_implementation }}
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.actual">
              {{ detail.signature.capability.actual_implementation ?? '—' }}
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.tls">{{ detail.key_establishment.label }}</NDescriptionsItem>
            <NDescriptionsItem :label="copy.expectedGroup">
              {{ detail.key_establishment.expected_group }}
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.observedGroup">
              {{ detail.observed_groups?.join(' / ') ?? copy.unavailable }}
            </NDescriptionsItem>
            <NDescriptionsItem v-for="entry in metricOptions" :key="entry.value" :label="entry.label">
              {{ number(resultMetric(detail, entry.value)) }}
              <small v-if="resultMetricReason(detail, entry.value)" class="evidence-reason">
                {{ resultMetricReason(detail, entry.value) }}
              </small>
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.counts">
              {{
                detail.counts
                  ? `${detail.counts.accepted} / ${detail.counts.rejected} / ${detail.counts.unknown} / ${detail.counts.not_sent}`
                  : '—'
              }}
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.digest">
              <code>{{ detail.dataset.dataset_digest ?? '—' }}</code>
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.environment">
              <code>{{ detail.result?.environment_digest ?? '—' }}</code>
            </NDescriptionsItem>
            <NDescriptionsItem :label="copy.reasons">{{ detailReasons }}</NDescriptionsItem>
          </NDescriptions>
          <NCollapse class="evidence-collapse">
            <NCollapseItem :title="copy.raw">
              <pre>{{ detailRaw }}</pre>
            </NCollapseItem>
          </NCollapse>
        </template>
        <template #footer>
          <NButton v-if="detail" type="primary" :disabled="!detail.run_materialized" @click="openRun(detail)">
            {{ copy.openRun }}
          </NButton>
        </template>
      </NDrawerContent>
    </NDrawer>
  </section>
</template>

<style scoped>
.result-explorer {
  --result-ink: #172b4d;
  --result-muted: #70819a;
  --result-line: #e3eaf2;
  --result-paper: #fff;
  --result-soft: #f6f8fc;
  --result-blue: #2455db;
  color: var(--result-ink);
  min-width: 0;
}
.result-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  margin-bottom: 22px;
}
.eyebrow {
  color: var(--result-blue);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 1.8px;
}
.result-heading h2 {
  margin: 6px 0;
  font-size: 23px;
  font-weight: 700;
  letter-spacing: -0.5px;
}
.result-heading p {
  margin: 0;
  color: var(--result-muted);
  font-size: 12px;
  line-height: 1.7;
}
.heading-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.result-alert {
  margin-bottom: 16px;
}
.result-layout {
  display: grid;
  grid-template-columns: 232px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}
.result-sidebar,
.analysis-panel {
  border: 1px solid var(--result-line);
  border-radius: 10px;
  background: var(--result-paper);
  min-width: 0;
}
.sidebar-section {
  padding: 16px;
  min-width: 0;
}
.sidebar-section + .sidebar-section {
  border-top: 1px solid var(--result-line);
}
.sidebar-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  margin-bottom: 14px;
}
.sidebar-heading h3 {
  font-size: 12px;
  font-weight: 700;
  margin: 0;
}
.history-list {
  display: grid;
  gap: 6px;
  max-height: 226px;
  overflow: auto;
  scrollbar-width: thin;
}
.history-item {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 5px 8px;
  padding: 10px;
  border: 1px solid transparent;
  border-radius: 6px;
  text-align: left;
  cursor: pointer;
  background: transparent;
  font: inherit;
  color: inherit;
}
.history-item:hover {
  background: var(--result-soft);
}
.history-item.selected {
  background: rgba(36, 85, 219, 0.055);
  border-color: rgba(36, 85, 219, 0.24);
}
.history-date {
  font-size: 11px;
  font-weight: 650;
}
.history-count,
.history-id,
.history-state {
  font-size: 10px;
  color: var(--result-muted);
}
.history-id {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}
.history-count,
.history-state {
  text-align: right;
}
.history-state.success,
.success-text {
  color: #138c84;
}
.history-state.error {
  color: #c35151;
}
.history-state.info {
  color: var(--result-blue);
}
.history-state.warning,
.warning-text {
  color: #b38225;
}
.sidebar-empty {
  padding: 12px 0;
  line-height: 1.7;
  font-size: 12px;
  color: var(--result-muted);
}
.sidebar-total {
  display: block;
  font-size: 10px;
  color: var(--result-muted);
  margin-top: 12px;
}
.history-pagination {
  margin-top: 12px;
}
.filter-field {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  gap: 7px;
  margin-top: 17px;
  font-size: 11px;
  font-weight: 500;
}
.filter-field > span {
  color: var(--result-muted);
}
.filter-field :deep(.n-select),
.chart-controls :deep(.n-select) {
  min-width: 0;
  max-width: 100%;
}
.scope-counter {
  margin: 20px 0 0;
  font-size: 11px;
  color: var(--result-muted);
  padding-top: 14px;
  border-top: 1px solid var(--result-line);
}
.scope-counter b {
  color: var(--result-ink);
  font-variant-numeric: tabular-nums;
}
.result-main {
  min-width: 0;
}
.group-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin: 2px 0 18px;
}
.group-identity {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}
.group-identity > span,
.group-identity > small {
  font-size: 11px;
  color: var(--result-muted);
}
.group-identity strong {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 15px;
}
.summary-strip {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  border: 1px solid var(--result-line);
  background: var(--result-paper);
  border-radius: 9px;
  margin-bottom: 20px;
}
.summary-strip > div {
  padding: 15px 19px;
  min-width: 0;
}
.summary-strip > div + div {
  border-left: 1px solid var(--result-line);
}
.summary-strip span {
  display: block;
  color: var(--result-muted);
  font-size: 11px;
  margin-bottom: 5px;
}
.summary-strip strong {
  font-size: 25px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  line-height: 1.4;
}
.summary-strip small {
  font-size: 15px;
  color: var(--result-muted);
  font-weight: 400;
}
.extra-counts {
  display: flex;
  gap: 18px;
  margin: -10px 0 16px;
  color: var(--result-muted);
  font-size: 11px;
}
.analysis-topline {
  min-height: 58px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 19px;
  border-bottom: 1px solid var(--result-line);
}
.view-tabs {
  display: flex;
  gap: 24px;
  align-self: stretch;
}
.view-tabs button {
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--result-muted);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  padding: 17px 0 15px;
  white-space: nowrap;
}
.view-tabs button.active {
  color: var(--result-blue);
  border-bottom-color: var(--result-blue);
  font-weight: 650;
}
.view-tabs button span {
  margin-left: 4px;
  padding: 2px 5px;
  background: var(--result-soft);
  color: var(--result-muted);
  border-radius: 4px;
  font-size: 10px;
}
.chart-presentation {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 18px 21px 0;
}
.chart-modes {
  display: inline-flex;
  background: var(--result-soft);
  border: 1px solid var(--result-line);
  border-radius: 6px;
  padding: 3px;
  gap: 3px;
}
.chart-modes button {
  border: 0;
  border-radius: 4px;
  color: var(--result-muted);
  background: transparent;
  font: inherit;
  font-size: 11px;
  padding: 6px 13px;
  cursor: pointer;
  white-space: nowrap;
}
.chart-modes button.selected {
  color: var(--result-blue);
  background: #fff;
  box-shadow: 0 1px 4px #172b4d0d;
  font-weight: 600;
}
.chart-modes button:focus-visible {
  outline: 2px solid var(--result-blue);
  outline-offset: 1px;
}
.heatmap-options {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
}
.heatmap-options :deep(.n-checkbox__label) {
  color: var(--result-muted);
  font-size: 11px;
}
.chart-controls {
  display: flex;
  align-items: flex-end;
  gap: 18px;
  padding: 20px 21px 12px;
  flex-wrap: wrap;
}
.chart-controls label {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 7px;
  font-size: 10px;
  color: var(--result-muted);
}
.metric-control {
  flex: 1;
  min-width: 190px;
  max-width: 280px;
}
.order-control {
  width: 165px;
}
.chart-controls .scale-control {
  display: grid;
  grid-template-columns: auto auto;
  align-items: center;
  gap: 8px;
  padding-bottom: 6px;
}
.scale-control > span {
  grid-column: span 2;
}
.scale-control small {
  font-size: 10px;
}
.condition-control {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 21px 12px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--result-muted);
}
.condition-control :deep(.n-select) {
  min-width: 0;
  max-width: min(240px, 100%);
}
.metric-description {
  display: flex;
  gap: 8px;
  align-items: baseline;
  margin: 2px 21px 14px;
  font-size: 11px;
  color: var(--result-muted);
  line-height: 1.6;
}
.metric-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--result-blue);
  flex-shrink: 0;
}
.chart-view {
  padding: 5px 21px 18px;
}
.chart-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 11px;
  padding: 8px 0 5px;
}
.chart-meta strong {
  font-weight: 600;
}
.chart-meta > span {
  color: var(--result-muted);
}
.chart-meta .scroll-hint {
  margin-left: auto;
  color: var(--result-blue);
  font-size: 10px;
}
.chart-legend {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  padding: 7px 0 4px;
  font-size: 10px;
  color: var(--result-muted);
}
.chart-legend span {
  display: flex;
  gap: 6px;
  align-items: center;
}
.chart-legend i {
  width: 8px;
  height: 8px;
  border-radius: 2px;
}
.chart-caption {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 12px;
  border-top: 1px solid var(--result-line);
  color: var(--result-muted);
  font-size: 10px;
  line-height: 1.7;
}
.excluded-note {
  font-size: 10px;
  line-height: 1.6;
  color: #b38225;
  margin: 7px 0 0;
}
.chart-empty {
  display: flex;
  min-height: 300px;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  gap: 10px;
  padding: 24px;
  text-align: center;
}
.chart-empty p {
  font-size: 12px;
  color: var(--result-muted);
  margin: 0;
}
.table-view {
  padding: 10px 20px 16px;
}
.table-caption {
  font-size: 11px;
  color: var(--result-muted);
  margin: 14px 0 0;
}
:deep(.result-cell) {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 11px;
}
:deep(.result-cell strong) {
  font-weight: 600;
}
:deep(.result-cell small) {
  color: var(--result-muted);
  font-size: 10px;
}
:deep(.result-actions) {
  display: flex;
  gap: 9px;
  align-items: center;
}
:deep(.result-number) {
  font-variant-numeric: tabular-nums;
}
.results-empty {
  min-height: 520px;
  border: 1px solid var(--result-line);
  border-radius: 10px;
  background: var(--result-paper);
  display: flex;
  justify-content: center;
  align-items: center;
  text-align: center;
  flex-direction: column;
  padding: 36px;
}
.results-empty h3 {
  font-size: 18px;
  margin: 22px 0 8px;
}
.results-empty p {
  font-size: 12px;
  color: var(--result-muted);
  margin: 0 0 22px;
  max-width: 340px;
  line-height: 1.8;
}
.empty-chart-symbol {
  display: flex;
  width: 72px;
  height: 62px;
  align-items: flex-end;
  justify-content: center;
  gap: 6px;
  padding: 12px;
  border: 1px solid var(--result-line);
  border-radius: 10px;
}
.empty-chart-symbol i {
  width: 8px;
  border-radius: 2px 2px 0 0;
  background: #a9bce9;
  height: 16px;
}
.empty-chart-symbol i:nth-child(2) {
  height: 32px;
  background: #2455db;
}
.empty-chart-symbol i:nth-child(3) {
  height: 23px;
  background: #138c84;
}
.empty-chart-symbol i:nth-child(4) {
  height: 36px;
  background: #7695db;
}
.evidence-heading {
  display: flex;
  gap: 12px;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
  font-size: 13px;
}
.evidence-fields :deep(.n-descriptions-table-content) {
  word-break: break-word;
}
.evidence-fields code {
  font-size: 10px;
  word-break: break-all;
}
.evidence-reason {
  display: block;
  color: #b38225;
  margin-top: 4px;
}
.evidence-collapse {
  margin-top: 20px;
}
.evidence-collapse pre {
  font-size: 10px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  padding: 12px;
  border: 1px solid var(--result-line);
  border-radius: 6px;
  max-height: 400px;
  overflow: auto;
}
button:focus-visible {
  outline: 2px solid var(--result-blue);
  outline-offset: 3px;
}
:global(.dark) .result-explorer {
  --result-ink: #d8e3f5;
  --result-muted: #91a0b7;
  --result-line: #2d394d;
  --result-paper: #1e2633;
  --result-soft: #263244;
  --result-blue: #86a7ff;
}
@media (max-width: 1050px) {
  .result-layout {
    grid-template-columns: 210px minmax(0, 1fr);
    gap: 14px;
  }
  .result-heading {
    align-items: flex-start;
  }
  .summary-strip > div {
    padding: 13px;
  }
  .analysis-topline {
    padding-inline: 15px;
  }
  .view-tabs {
    gap: 15px;
  }
  .chart-controls {
    gap: 12px;
  }
}
@media (max-width: 820px) {
  .result-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .result-sidebar {
    display: grid;
    grid-template-columns: minmax(0, 0.85fr) minmax(0, 1.15fr);
  }
  .sidebar-section + .sidebar-section {
    border-top: 0;
    border-left: 1px solid var(--result-line);
  }
  .history-list {
    max-height: 240px;
  }
  .filter-field {
    margin-top: 12px;
  }
  .result-heading {
    flex-direction: column;
    gap: 12px;
  }
  .heading-actions {
    justify-content: flex-start;
  }
}
@media (max-width: 540px) {
  .result-sidebar {
    display: block;
  }
  .history-list {
    max-height: 150px;
  }
  .sidebar-section + .sidebar-section {
    border-left: 0;
    border-top: 1px solid var(--result-line);
  }
  .filter-section {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 12px;
  }
  .filter-section .sidebar-heading,
  .scope-counter {
    grid-column: span 2;
    margin: 0;
  }
  .filter-field {
    margin: 0;
  }
  .summary-strip {
    grid-template-columns: repeat(2, 1fr);
  }
  .summary-strip > div:nth-child(3) {
    border-left: 0;
  }
  .summary-strip > div:nth-child(n + 3) {
    border-top: 1px solid var(--result-line);
  }
  .analysis-topline {
    flex-wrap: wrap;
    padding-bottom: 8px;
  }
  .analysis-topline :deep(.n-button) {
    margin-left: auto;
  }
  .chart-controls,
  .chart-view {
    padding-inline: 12px;
  }
  .chart-controls .metric-control {
    min-width: 100%;
    max-width: none;
  }
  .metric-description {
    margin-inline: 12px;
  }
  .table-view {
    padding-inline: 10px;
  }
  .group-identity {
    gap: 7px;
  }
  .group-identity > small {
    flex-basis: 100%;
  }
  .results-empty {
    min-height: 340px;
  }
}
</style>
