<!-- Presentational panel. Route state and IO are owned by workbench.vue. -->
<script setup lang="ts">
import { computed, defineAsyncComponent, h, ref, watch } from 'vue';
import { NAlert, NButton, NDataTable, NInput, NProgress, NSelect, NSpin, NTag, useThemeVars } from 'naive-ui';
import type { DataTableColumns } from 'naive-ui';
import type { Payment, TlsProfile } from '@/service/pqc/generated/contracts';
import type { CapabilityEntry, DatasetOverview, RunView, StartSelection } from '@/service/pqc/types';
import ProcessingChain from '../../dashboard/modules/processing-chain.vue';
import { workbenchCopy } from './workbench-copy';

defineOptions({ name: 'PqcPaymentWorkbenchPanel' });

interface Props {
  dataset: DatasetOverview | null;
  payments: Payment[];
  total: number | null;
  page: number;
  itemsReady: boolean;
  capabilities: CapabilityEntry[];
  profiles: TlsProfile[];
  runView: RunView | null;
  busy: boolean;
  refreshing: boolean;
  runLoading: boolean;
  error: string | null;
  demoAvailable: boolean;
  capabilityLoading: boolean;
  locale?: string;
}
interface PaymentTableRow extends Payment {
  result: RunView['items'][number] | null;
}
type TimingKey =
  | 'batch_elapsed_ms'
  | 'native_wall_ms'
  | 'sign_compute_ns'
  | 'verify_compute_ns'
  | 'tls_phase_observed_ms';
type TagType = 'default' | 'success' | 'warning' | 'error' | 'info';

const props = withDefaults(defineProps<Props>(), { locale: 'zh-CN' });
const emit = defineEmits<{
  generate: [count: number, seed: number];
  freeze: [];
  start: [selection: StartSelection];
  cancel: [runId: string];
  page: [page: number];
  refresh: [];
  configure: [];
  results: [];
}>();

const ui = computed(() => (props.locale.toLowerCase().startsWith('en') ? workbenchCopy.en : workbenchCopy.zh));
const AcceptanceCurve = defineAsyncComponent(() => import('../../dashboard/modules/acceptance-curve.vue'));
const curveOpen = ref(false);
const theme = useThemeVars();
const colors = computed(() => ({
  '--w-surface': theme.value.cardColor,
  '--w-text': theme.value.textColor1,
  '--w-muted': theme.value.textColor3,
  '--w-border': theme.value.borderColor,
  '--w-tint': theme.value.tableHeaderColor,
  '--w-primary': theme.value.primaryColor,
  '--text-color-3': theme.value.textColor3,
  '--divider-color': theme.value.dividerColor,
  '--card-color': theme.value.cardColor
}));
const query = ref('');
const stateFilter = ref<string | null>(null);
const ACTIVE_RUN_STATES = new Set(['QUEUED', 'PREFLIGHT', 'PREPARING', 'RUNNING', 'FINALIZING']);
const summary = computed(() => props.runView?.summary ?? null);
const summaryConfig = computed(() => summary.value?.config ?? null);
const recentEvents = computed(() =>
  (props.runView?.events ?? [])
    .filter(event => event.run_id === summary.value?.run_id)
    .slice()
    .sort((left, right) => right.seq - left.seq)
    .slice(0, 20)
);
const runHasActiveState = computed(() => !!summary.value && ACTIVE_RUN_STATES.has(summary.value.state));
const canCancel = computed(() => props.runView?.displayMode === 'realtime' && runHasActiveState.value && !props.busy);
const runDatasetMatches = computed(() => {
  const dataset = props.dataset;
  const runSummary = summary.value;
  return (
    dataset?.state === 'FROZEN' &&
    dataset.dataset_digest !== null &&
    !!runSummary &&
    runSummary.dataset_id === dataset.dataset_id &&
    runSummary.dataset_digest === dataset.dataset_digest
  );
});
const resultsByPaymentId = computed(() => {
  if (!runDatasetMatches.value) return new Map<string, RunView['items'][number]>();
  return new Map((props.runView?.items ?? []).map(item => [item.payment_id, item]));
});
const rows = computed<PaymentTableRow[]>(() =>
  props.itemsReady
    ? props.payments.map(payment => ({
        ...payment,
        result: resultsByPaymentId.value.get(payment.payment_id) ?? null
      }))
    : []
);
const filteredRows = computed(() => {
  const search = query.value.trim().toLowerCase();
  return rows.value.filter(row => {
    const matchesQuery =
      !search ||
      [row.payment_id, row.payer_id, row.payee_id, row.purpose].some(value => value.toLowerCase().includes(search));
    return matchesQuery && (!stateFilter.value || (row.result?.state ?? 'NONE') === stateFilter.value);
  });
});
const hasFilters = computed(() => !!query.value.trim() || !!stateFilter.value);
const stateOptions = computed(() => [
  { label: ui.value.accepted, value: 'ACCEPTED' },
  { label: ui.value.rejected, value: 'REJECTED' },
  { label: ui.value.unknown, value: 'UNKNOWN' },
  { label: ui.value.processing, value: 'PENDING' },
  { label: ui.value.notSent, value: 'NOT_SENT' },
  { label: ui.value.noOutcome, value: 'NONE' }
]);
const pagination = computed(() => ({
  page: props.page,
  pageSize: 50,
  itemCount: props.total ?? 0,
  showSizePicker: false,
  onUpdatePage: (nextPage: number) => emit('page', nextPage)
}));
const confirmedCount = computed(() =>
  summary.value ? summary.value.counts.accepted + summary.value.counts.rejected : null
);
const confirmedPercent = computed(() => {
  const counts = summary.value?.counts;
  if (!counts || counts.total === 0 || confirmedCount.value === null) return null;
  return Math.min(100, (confirmedCount.value / counts.total) * 100);
});
const stateTone = computed(() => {
  const state = summary.value?.state;
  if (state === 'COMPLETED') return 'success';
  if (state === 'FAILED') return 'error';
  if (state === 'COMPLETED_WITH_REJECTIONS' || state === 'RECOVERY_REQUIRED') return 'warning';
  return runHasActiveState.value ? 'active' : 'neutral';
});
const rawConfiguration = computed(() =>
  summary.value
    ? JSON.stringify(
        {
          config: summary.value.config,
          environment_digest: props.runView?.result?.environment_digest ?? null,
          build_ids: props.runView?.result?.build_ids ?? null
        },
        null,
        2
      )
    : ''
);
const timingRows = computed<{ key: TimingKey; label: string }[]>(() => [
  { key: 'native_wall_ms', label: ui.value.native },
  { key: 'sign_compute_ns', label: ui.value.sign },
  { key: 'verify_compute_ns', label: ui.value.verify },
  { key: 'tls_phase_observed_ms', label: ui.value.tls }
]);

function itemStatus(result: PaymentTableRow['result']): { label: string; type: TagType; reason: string | null } {
  if (!result) return { label: ui.value.noOutcome, type: 'default', reason: null };
  const labels = {
    PENDING: ui.value.processing,
    ACCEPTED: ui.value.accepted,
    REJECTED: ui.value.rejected,
    NOT_SENT: ui.value.notSent,
    UNKNOWN: ui.value.unknown
  };
  const types: Record<typeof result.state, TagType> = {
    PENDING: 'info',
    ACCEPTED: 'success',
    REJECTED: 'error',
    NOT_SENT: 'default',
    UNKNOWN: 'warning'
  };
  return {
    label: labels[result.state],
    type: types[result.state],
    reason: result.state === 'REJECTED' || result.state === 'UNKNOWN' ? result.reason_code : null
  };
}
function formatAmount(amountFen: number): string {
  return `¥${(amountFen / 100).toFixed(2)}`;
}
function formatObserved(value: number | null, unit: string, reason: string | null): string {
  if (value === null) return `${ui.value.unavailable} · ${reason ?? ui.value.noReason}`;
  return `${value.toLocaleString(props.locale, { maximumFractionDigits: 4 })} ${unit}`;
}
function formatTiming(key: TimingKey): string {
  const result = props.runView?.result;
  if (!result) return `${ui.value.unavailable} · ${ui.value.noResult}`;
  const raw = result.timings[key];
  const value = raw === null ? null : key.endsWith('_ns') ? raw / 1_000_000 : raw;
  return formatObserved(value, 'ms', result.timings.reason_codes[key]);
}
function formatThroughput(): string {
  const result = props.runView?.result;
  if (!result) return `${ui.value.unavailable} · ${ui.value.noResult}`;
  return formatObserved(result.accepted_throughput, ui.value.perSecond, result.throughput_reason_code);
}
function formatAlgorithm(): string {
  const algorithm = summaryConfig.value?.algorithm;
  if (!algorithm) return ui.value.unavailable;
  return `${algorithm.algorithm_id} / ${algorithm.parameter_set_id} / ${algorithm.implementation_id}`;
}
function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(props.locale, { hour12: false });
}
function emitCancel(): void {
  if (canCancel.value && summary.value) emit('cancel', summary.value.run_id);
}
function emitRefresh(): void {
  if (!props.refreshing) emit('refresh');
}
function clearFilters(): void {
  query.value = '';
  stateFilter.value = null;
}
function toggleCurve(event: Event): void {
  curveOpen.value = (event.target as HTMLDetailsElement).open;
}

const columns = computed<DataTableColumns<PaymentTableRow>>(() => [
  {
    title: ui.value.instruction,
    key: 'payment_id',
    width: 180,
    ellipsis: { tooltip: true },
    render: row => h('span', { class: 'mono-text' }, row.payment_id)
  },
  {
    title: ui.value.parties,
    key: 'counterparties',
    minWidth: 170,
    ellipsis: { tooltip: true },
    render: row =>
      h('div', { class: 'counterparty-cell' }, [
        h('span', row.payer_id),
        h('span', { class: 'counterparty-sub' }, `→ ${row.payee_id}`)
      ])
  },
  {
    title: ui.value.amount,
    key: 'amount_fen',
    width: 110,
    align: 'right',
    render: row => h('span', { class: 'amount-text' }, formatAmount(row.amount_fen))
  },
  { title: ui.value.purpose, key: 'purpose', minWidth: 140, ellipsis: { tooltip: true } },
  {
    title: ui.value.outcome,
    key: 'result',
    width: 190,
    render: row => {
      const status = itemStatus(row.result);
      return h('div', { class: 'result-cell' }, [
        h(NTag, { size: 'small', type: status.type, bordered: false }, { default: () => status.label }),
        status.reason ? h('span', { class: 'result-reason' }, `${ui.value.reason}：${status.reason}`) : null
      ]);
    }
  }
]);
watch(() => [props.page, props.dataset?.dataset_id, props.runView?.summary.run_id], clearFilters);
</script>

<template>
  <main class="payment-workbench" :style="colors">
    <header class="page-header">
      <div class="page-heading">
        <h2>{{ ui.title }}</h2>
        <p>{{ ui.subtitle }}</p>
      </div>
      <div class="header-actions">
        <NButton size="small" @click="emit('results')">
          <span class="back-arrow" aria-hidden="true">←</span>
          {{ ui.results }}
        </NButton>
        <NButton
          data-testid="pqc-payment-refresh"
          size="small"
          :loading="refreshing"
          :disabled="refreshing"
          @click="emitRefresh"
        >
          {{ ui.refresh }}
        </NButton>
      </div>
    </header>
    <NAlert v-if="error" type="error" :show-icon="true">{{ error }}</NAlert>
    <div v-if="runLoading" class="loading-run" role="status">
      <NSpin size="small" />
      <span>{{ ui.loadingRows }}</span>
    </div>

    <div class="detail-grid">
      <section class="surface-card run-card" aria-labelledby="run-state-title">
        <div class="card-header">
          <div>
            <span class="card-eyebrow">{{ ui.run }}</span>
            <h2 id="run-state-title" data-testid="pqc-current-run-state" :class="`state-${stateTone}`">
              {{ summary ? ui.states[summary.state] : ui.empty }}
            </h2>
          </div>
          <span v-if="runView" class="display-mode" :class="{ 'is-live': runView.displayMode === 'realtime' }">
            <span class="mode-dot" />
            {{ runView.displayMode === 'history' ? ui.history : ui.realtime }}
          </span>
        </div>
        <template v-if="summary">
          <div class="run-identity">
            <span>Run ID</span>
            <code>{{ summary.run_id }}</code>
          </div>
          <div class="metric-grid">
            <div class="metric-tile accepted-metric">
              <span>{{ ui.accepted }}</span>
              <strong>{{ summary.counts.accepted.toLocaleString() }}</strong>
            </div>
            <div class="metric-tile rejected-metric">
              <span>{{ ui.rejected }}</span>
              <strong>{{ summary.counts.rejected.toLocaleString() }}</strong>
            </div>
            <div class="metric-tile warning-metric">
              <span>{{ ui.unknown }}</span>
              <strong>{{ summary.counts.unknown.toLocaleString() }}</strong>
            </div>
            <div class="metric-tile">
              <span>{{ ui.pending }}</span>
              <strong>{{ summary.counts.pending.toLocaleString() }}</strong>
            </div>
            <div class="metric-tile">
              <span>{{ ui.notSent }}</span>
              <strong>{{ summary.counts.not_sent.toLocaleString() }}</strong>
            </div>
          </div>
          <div v-if="confirmedPercent !== null" class="progress-block">
            <div class="progress-label">
              <span>{{ ui.confirmed }}</span>
              <strong>{{ confirmedCount?.toLocaleString() }} / {{ summary.counts.total.toLocaleString() }}</strong>
            </div>
            <NProgress :percentage="confirmedPercent" :show-indicator="false" :height="6" />
          </div>
          <dl class="config-list">
            <div>
              <dt>{{ ui.signature }}</dt>
              <dd>{{ formatAlgorithm() }}</dd>
            </div>
            <div>
              <dt>{{ ui.profile }}</dt>
              <dd>{{ summary.config.tls_profile_id }}</dd>
            </div>
            <div>
              <dt>{{ ui.packet }}</dt>
              <dd>{{ summary.config.packet_size }} {{ ui.records }}</dd>
            </div>
          </dl>
          <div class="run-footer">
            <span>{{ ui.updated }} {{ formatDate(summary.updated_at) }}</span>
            <NButton
              v-if="canCancel"
              data-testid="pqc-payment-cancel"
              size="small"
              type="warning"
              secondary
              @click="emitCancel"
            >
              {{ ui.cancel }}
            </NButton>
          </div>
        </template>
        <div v-else class="run-empty">
          <p>{{ ui.emptyDescription }}</p>
          <NButton secondary type="primary" size="small" @click="emit('configure')">{{ ui.configure }}</NButton>
        </div>
      </section>

      <section class="surface-card timing-card" data-testid="pqc-technical-details" aria-labelledby="timing-title">
        <div class="card-header">
          <div>
            <h3 id="timing-title">{{ ui.timing }}</h3>
            <p>{{ ui.timingNote }}</p>
          </div>
          <span class="unit-label">ms</span>
        </div>
        <div class="primary-timings">
          <div>
            <span>{{ ui.elapsed }}</span>
            <strong :class="{ 'missing-value': !runView?.result || runView.result.timings.batch_elapsed_ms === null }">
              {{ formatTiming('batch_elapsed_ms') }}
            </strong>
          </div>
          <div>
            <span>{{ ui.throughput }}</span>
            <strong :class="{ 'missing-value': !runView?.result || runView.result.accepted_throughput === null }">
              {{ formatThroughput() }}
            </strong>
          </div>
        </div>
        <dl class="observation-list">
          <div v-for="item in timingRows" :key="item.key">
            <dt>
              <span class="timing-mark" :class="`mark-${item.key}`" />
              {{ item.label }}
            </dt>
            <dd :class="{ 'missing-value': !runView?.result || runView.result.timings[item.key] === null }">
              {{ formatTiming(item.key) }}
            </dd>
          </div>
        </dl>
        <p class="timing-footnote">{{ ui.tlsNote }}</p>
      </section>
    </div>

    <section class="surface-card table-card" aria-labelledby="payment-table-title">
      <div class="table-heading">
        <div>
          <h3 id="payment-table-title">{{ ui.table }}</h3>
          <p>{{ ui.tableNote }}</p>
        </div>
        <span class="record-total">
          {{ ui.total }}
          <strong>{{ total === null ? '—' : total.toLocaleString() }}</strong>
          {{ ui.records }}
        </span>
      </div>
      <div v-if="dataset" class="dataset-strip">
        <span>
          {{ ui.dataset }}
          <code>{{ dataset.dataset_id.slice(0, 8) }}</code>
        </span>
        <span class="dataset-state">{{ dataset.state === 'FROZEN' ? ui.frozen : ui.draft }}</span>
        <details class="dataset-meta">
          <summary>{{ ui.digest }}</summary>
          <dl>
            <div>
              <dt>{{ ui.digest }}</dt>
              <dd>
                <code>{{ dataset.dataset_digest ?? ui.unavailable }}</code>
              </dd>
            </div>
            <div>
              <dt>{{ ui.seed }}</dt>
              <dd>{{ dataset.seed }}</dd>
            </div>
            <div>
              <dt>{{ ui.generator }}</dt>
              <dd>{{ dataset.generator_version }}</dd>
            </div>
          </dl>
        </details>
      </div>
      <NAlert
        v-if="runView && dataset && !runDatasetMatches"
        class="dataset-binding-alert"
        type="warning"
        :show-icon="false"
      >
        {{ ui.bindingError }}
      </NAlert>
      <div class="table-toolbar">
        <NInput
          v-model:value="query"
          clearable
          :placeholder="ui.search"
          :aria-label="ui.search"
          class="payment-search"
        />
        <NSelect
          v-model:value="stateFilter"
          clearable
          :placeholder="ui.allStates"
          :aria-label="ui.allStates"
          :options="stateOptions"
          class="payment-state-filter"
        />
        <NButton v-if="hasFilters" quaternary size="small" @click="clearFilters">{{ ui.clearFilters }}</NButton>
      </div>
      <div class="table-context">
        <span>{{ ui.currentPageOnly }}</span>
        <strong v-if="itemsReady">{{ ui.visibleRows }} {{ filteredRows.length }} / {{ rows.length }}</strong>
      </div>
      <div data-testid="pqc-payment-pagination-50" class="table-container">
        <NDataTable
          remote
          :columns="columns"
          :data="filteredRows"
          :pagination="itemsReady ? pagination : false"
          :loading="!itemsReady && !!dataset && !error"
          :row-key="row => row.payment_id"
          :scroll-x="790"
          :max-height="420"
          size="small"
          :bordered="false"
        >
          <template #empty>
            <p class="table-empty">
              {{ itemsReady ? (hasFilters ? ui.noRows : ui.emptyRows) : error ? ui.loadingFailed : ui.loadingRows }}
            </p>
          </template>
        </NDataTable>
        <p class="pagination-note">{{ ui.page }} {{ page }} {{ ui.pageSuffix }} · {{ ui.perPage }}</p>
      </div>
    </section>

    <details class="surface-card evidence-card">
      <summary>
        <div>
          <h3>{{ ui.evidence }}</h3>
          <p>{{ ui.evidenceNote }}</p>
        </div>
        <span class="evidence-chevron" aria-hidden="true">⌄</span>
      </summary>
      <div class="evidence-body">
        <ProcessingChain :run-view="runView" />
        <details class="diagnostic-section" @toggle="toggleCurve">
          <summary>{{ ui.acceptanceCurve }}</summary>
          <AcceptanceCurve
            v-if="curveOpen"
            :has-run="!!runView"
            :active="runHasActiveState"
            :points="runView?.acceptanceCurve ?? []"
            :throughput="runView?.result?.accepted_throughput ?? null"
            :throughput-reason="runView?.result?.throughput_reason_code ?? null"
          />
          <p v-if="runView?.acceptanceCurveReasonCode" class="diagnostic-note">
            {{ ui.reason }}：{{ runView.acceptanceCurveReasonCode }}
          </p>
        </details>
        <details class="diagnostic-section">
          <summary>{{ ui.recentEvents }}</summary>
          <p class="diagnostic-note">{{ ui.recentEventsNote }}</p>
          <ol v-if="recentEvents.length" class="event-list" data-testid="pqc-run-events">
            <li v-for="event in recentEvents" :key="`${event.run_id}:${event.seq}`" class="event-row">
              <span class="event-seq">#{{ event.seq }}</span>
              <div class="event-main">
                <code>{{ event.event_type }}</code>
                <time :datetime="event.occurred_at">{{ formatDate(event.occurred_at) }}</time>
              </div>
              <code class="event-reason">{{ event.reason_code }}</code>
            </li>
          </ol>
          <p v-else class="diagnostic-note">{{ ui.noEvents }}</p>
        </details>
        <details v-if="summary" class="raw-config">
          <summary>{{ ui.fullConfig }}</summary>
          <pre>{{ rawConfiguration }}</pre>
        </details>
      </div>
    </details>
  </main>
</template>

<style scoped>
.payment-workbench {
  display: grid;
  gap: 20px;
  min-width: 0;
  color: var(--w-text);
}
.page-header,
.header-actions,
.card-header,
.table-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.page-heading h2 {
  margin: 0 0 7px;
  font-size: 23px;
  font-weight: 650;
  letter-spacing: -0.5px;
}
.page-heading p,
.card-header p,
.table-heading p {
  margin: 0;
  color: var(--w-muted);
  font-size: 12px;
  line-height: 1.7;
}
.header-actions {
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 9px;
}
.back-arrow {
  margin-right: 7px;
}
.loading-run {
  display: flex;
  align-items: center;
  gap: 9px;
  color: var(--w-muted);
  font-size: 12px;
}
.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  gap: 20px;
  align-items: stretch;
}
.surface-card {
  min-width: 0;
  padding: 22px 24px;
  border: 1px solid var(--w-border);
  border-radius: 12px;
  background: var(--w-surface);
}
.card-header {
  align-items: flex-start;
}
.card-header h2 {
  margin: 5px 0 0;
  font-size: 22px;
  line-height: 1.4;
  font-weight: 600;
}
.card-header h3,
.table-heading h3,
.evidence-card h3 {
  margin: 0 0 5px;
  font-size: 15px;
  font-weight: 650;
}
.card-eyebrow {
  color: var(--w-muted);
  font-size: 11px;
}
.display-mode {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border-radius: 5px;
  background: var(--w-tint);
  color: var(--w-muted);
  font-size: 11px;
  white-space: nowrap;
}
.mode-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
}
.display-mode.is-live {
  color: var(--w-primary);
  background: color-mix(in srgb, var(--w-primary) 7%, var(--w-surface));
}
.state-success {
  color: #168365;
}
.state-warning {
  color: #b47419;
}
.state-error {
  color: #c44444;
}
.state-active {
  color: var(--w-primary);
}
.run-identity {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 10px;
  font-size: 10px;
  color: var(--w-muted);
}
.run-identity code {
  color: var(--w-text);
  overflow-wrap: anywhere;
}
.metric-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  margin-top: 25px;
}
.metric-tile {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
}
.metric-tile > span {
  color: var(--w-muted);
  font-size: 10px;
  line-height: 1.5;
}
.metric-tile > strong {
  font-size: 25px;
  line-height: 1;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.accepted-metric > strong {
  color: #168365;
}
.rejected-metric > strong {
  color: #c44444;
}
.warning-metric > strong {
  color: #b47419;
}
.progress-block {
  margin-top: 23px;
}
.progress-label {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 9px;
  font-size: 10px;
  color: var(--w-muted);
}
.progress-label strong {
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}
.config-list {
  display: grid;
  gap: 10px;
  margin: 20px 0 0;
  padding-top: 17px;
  border-top: 1px solid var(--w-border);
}
.config-list > div {
  display: grid;
  grid-template-columns: 90px minmax(0, 1fr);
  gap: 10px;
  font-size: 11px;
}
.config-list dt {
  color: var(--w-muted);
}
.config-list dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.run-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 20px;
  color: var(--w-muted);
  font-size: 10px;
}
.run-empty {
  padding: 24px 0 7px;
}
.run-empty p {
  max-width: 360px;
  margin: 0 0 17px;
  font-size: 13px;
  line-height: 1.9;
  color: var(--w-muted);
}
.unit-label {
  color: var(--w-muted);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
}
.primary-timings {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
  margin: 25px 0 24px;
}
.primary-timings > div {
  display: grid;
  gap: 8px;
  align-content: start;
}
.primary-timings span {
  font-size: 11px;
  color: var(--w-muted);
}
.primary-timings strong {
  font-size: 22px;
  font-weight: 600;
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.primary-timings strong.missing-value {
  color: var(--w-muted);
  font-size: 12px;
  font-weight: 400;
}
.observation-list {
  display: grid;
  gap: 16px;
  margin: 0;
  padding-top: 19px;
  border-top: 1px solid var(--w-border);
}
.observation-list > div {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
}
.observation-list dt {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--w-muted);
  flex-shrink: 0;
}
.observation-list dd {
  margin: 0;
  text-align: right;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.observation-list dd.missing-value {
  color: var(--w-muted);
  font-size: 11px;
}
.timing-mark {
  flex-shrink: 0;
  width: 6px;
  height: 6px;
  border-radius: 2px;
  background: #697d95;
}
.mark-sign_compute_ns {
  background: #2455db;
}
.mark-verify_compute_ns {
  background: #159985;
}
.mark-tls_phase_observed_ms {
  background: #8062c2;
}
.timing-footnote {
  margin: 23px 0 0;
  color: var(--w-muted);
  font-size: 10px;
}
.record-total {
  color: var(--w-muted);
  font-size: 11px;
  white-space: nowrap;
}
.record-total strong {
  font-size: 15px;
  font-weight: 600;
  margin: 0 5px;
  color: var(--w-text);
  font-variant-numeric: tabular-nums;
}
.dataset-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 16px;
  margin-top: 17px;
  padding: 11px 13px;
  border-radius: 7px;
  background: var(--w-tint);
  font-size: 11px;
  color: var(--w-muted);
}
.dataset-strip code {
  margin-left: 7px;
  color: var(--w-text);
}
.dataset-state {
  color: #168365;
}
.dataset-meta {
  margin-left: auto;
}
.dataset-meta summary,
.raw-config summary {
  width: fit-content;
  cursor: pointer;
  border-radius: 3px;
}
.dataset-meta[open] {
  width: 100%;
  margin-left: 0;
}
.dataset-meta dl {
  display: grid;
  gap: 7px;
}
.dataset-meta dl > div {
  display: grid;
  grid-template-columns: 80px minmax(0, 1fr);
  gap: 8px;
}
.dataset-meta dd {
  margin: 0;
  color: var(--w-text);
  overflow-wrap: anywhere;
}
.dataset-meta dd code {
  margin-left: 0;
}
.dataset-binding-alert {
  margin-top: 14px;
}
.table-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-top: 21px;
}
.payment-search {
  flex: 1 1 250px;
  max-width: 440px;
}
.payment-state-filter {
  flex: 0 1 175px;
}
.table-context {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin: 10px 0 15px;
  color: var(--w-muted);
  font-size: 10px;
}
.table-context strong {
  font-weight: 400;
}
.table-container {
  min-width: 0;
}
.table-empty {
  margin: 17px 0;
  color: var(--w-muted);
  font-size: 12px;
}
.pagination-note {
  margin: 12px 0 0;
  color: var(--w-muted);
  font-size: 10px;
}
:deep(.counterparty-cell) {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 11px;
}
:deep(.counterparty-sub) {
  color: var(--w-muted);
  font-size: 10px;
}
:deep(.result-cell) {
  display: flex;
  align-items: flex-start;
  flex-direction: column;
  gap: 5px;
}
:deep(.result-reason) {
  font-size: 9px;
  color: var(--w-muted);
  overflow-wrap: anywhere;
}
:deep(.mono-text) {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
}
:deep(.amount-text) {
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  font-weight: 500;
}
.evidence-card {
  padding: 0;
}
.evidence-card > summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 15px;
  padding: 19px 24px;
  cursor: pointer;
  list-style: none;
  border-radius: 11px;
}
.evidence-card > summary::-webkit-details-marker {
  display: none;
}
.evidence-card > summary p {
  margin: 0;
  font-size: 11px;
  color: var(--w-muted);
}
.evidence-chevron {
  color: var(--w-muted);
  font-size: 17px;
  transition: transform 120ms ease;
}
.evidence-card[open] > summary .evidence-chevron {
  transform: rotate(180deg);
}
.evidence-card[open] > summary {
  border-bottom: 1px solid var(--w-border);
  border-radius: 11px 11px 0 0;
}
.evidence-body {
  padding: 10px 14px 20px;
}
.evidence-body :deep(.chain-card) {
  background: transparent;
  box-shadow: none;
}
.diagnostic-section {
  margin: 14px 10px 0;
  padding-top: 13px;
  border-top: 1px solid var(--w-border);
  font-size: 11px;
}
.diagnostic-section > summary {
  width: fit-content;
  cursor: pointer;
  color: var(--w-muted);
}
.diagnostic-section > summary:focus-visible {
  outline: 2px solid var(--w-primary);
  outline-offset: 3px;
}
.diagnostic-note {
  margin: 12px 0;
  color: var(--w-muted);
  font-size: 10px;
}
.event-list {
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
}
.event-row {
  display: grid;
  grid-template-columns: 45px minmax(0, 1fr) minmax(80px, 0.6fr);
  gap: 10px;
  align-items: start;
  padding: 11px 0;
  border-top: 1px solid var(--w-border);
}
.event-seq,
.event-main time {
  color: var(--w-muted);
  font-size: 10px;
}
.event-main {
  display: grid;
  gap: 5px;
  min-width: 0;
}
.event-main code,
.event-reason {
  overflow-wrap: anywhere;
  font-size: 10px;
}
.event-reason {
  color: var(--w-muted);
  text-align: right;
}
.raw-config {
  padding: 13px 10px 0;
  font-size: 11px;
  color: var(--w-muted);
}
.raw-config pre {
  max-height: 320px;
  overflow: auto;
  padding: 15px;
  border: 1px solid var(--w-border);
  border-radius: 7px;
  background: var(--w-tint);
  color: var(--w-text);
  font-size: 11px;
  line-height: 1.7;
}
.evidence-card > summary:focus-visible,
.dataset-meta summary:focus-visible,
.raw-config summary:focus-visible {
  outline: 2px solid var(--w-primary);
  outline-offset: 3px;
}
@media (max-width: 1100px) {
  .detail-grid {
    grid-template-columns: 1fr;
  }
  .metric-grid {
    gap: 14px;
  }
  .primary-timings {
    margin-top: 20px;
  }
}
@media (max-width: 640px) {
  .payment-workbench {
    gap: 16px;
  }
  .page-header {
    flex-direction: column;
    align-items: flex-start;
    gap: 12px;
  }
  .page-heading h2 {
    font-size: 20px;
  }
  .surface-card {
    padding: 18px 16px;
  }
  .detail-grid {
    gap: 16px;
  }
  .metric-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 20px 8px;
  }
  .metric-tile strong {
    font-size: 23px;
  }
  .card-header h2 {
    font-size: 20px;
  }
  .primary-timings {
    grid-template-columns: 1fr;
    gap: 15px;
  }
  .primary-timings > div {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 10px;
  }
  .primary-timings strong {
    font-size: 19px;
  }
  .observation-list > div {
    flex-wrap: wrap;
    gap: 7px;
  }
  .table-heading {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }
  .payment-search {
    max-width: none;
  }
  .payment-state-filter {
    flex-basis: 100%;
  }
  .dataset-meta {
    margin-left: 0;
  }
  .evidence-card {
    padding: 0;
  }
  .evidence-card > summary {
    padding: 17px 16px;
  }
  .evidence-body {
    padding: 6px 0 15px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .evidence-chevron {
    transition: none;
  }
}
</style>
