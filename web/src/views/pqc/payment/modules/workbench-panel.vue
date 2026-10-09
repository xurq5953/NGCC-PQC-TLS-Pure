<!-- Presentational panel. Route state and IO are owned by workbench.vue. -->
<script setup lang="ts">
import { computed, h, ref } from 'vue';
import { NTag } from 'naive-ui';
import type { DataTableColumns } from 'naive-ui';
import type { Payment, TlsProfile } from '@/service/pqc/generated/contracts';
import type { CapabilityEntry, DatasetOverview, RunView, StartSelection } from '@/service/pqc/types';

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
}

interface PaymentTableRow extends Payment {
  result: RunView['items'][number] | null;
}

const props = defineProps<Props>();

const emit = defineEmits<{
  generate: [count: number, seed: number];
  freeze: [];
  start: [selection: StartSelection];
  cancel: [runId: string];
  page: [page: number];
  refresh: [];
}>();

const generationCount = ref<1 | 100 | 1000>(100);
const seed = ref<number | null>(null);
const selectedCapabilityKey = ref<string | null>(null);
const selectedProfileId = ref<TlsProfile['id'] | null>(null);
const faultSelected = ref(false);

const ACTIVE_RUN_STATES = new Set(['QUEUED', 'PREFLIGHT', 'PREPARING', 'RUNNING', 'FINALIZING']);

function capabilityKey(entry: CapabilityEntry): string {
  const manifest = entry.manifest;
  return `${manifest.algorithm_id}::${manifest.parameter_set_id}::${manifest.implementation_id}`;
}

const signatureCapabilities = computed(() =>
  props.capabilities.filter(
    ({ manifest, capability }) =>
      manifest.kind === 'signature' &&
      manifest.algorithm_id === capability.algorithm_id &&
      manifest.parameter_set_id === capability.parameter_set_id &&
      manifest.implementation_id === capability.implementation_id
  )
);

const signatureOptions = computed(() =>
  signatureCapabilities.value.map(entry => {
    const { algorithm_id, parameter_set_id, implementation_id } = entry.manifest;
    const status = entry.capability.available
      ? '可用'
      : `不可用 · 原因：${entry.capability.reason_code ?? '未提供原因'}`;

    return {
      label: `${algorithm_id} / ${parameter_set_id} / ${implementation_id} · ${status}`,
      value: capabilityKey(entry),
      disabled: !entry.capability.available
    };
  })
);

const selectedCapability = computed(
  () => signatureCapabilities.value.find(entry => capabilityKey(entry) === selectedCapabilityKey.value) ?? null
);

const selectedProfile = computed(() => props.profiles.find(profile => profile.id === selectedProfileId.value) ?? null);

const runHasActiveState = computed(() => {
  const state = props.runView?.summary.state;
  return state !== undefined && ACTIVE_RUN_STATES.has(state);
});
const canCancel = computed(() => props.runView?.displayMode === 'realtime' && runHasActiveState.value && !props.busy);

const validSeed = computed(
  () => seed.value !== null && Number.isInteger(seed.value) && seed.value >= 0 && seed.value <= 0xffffffff
);

const canGenerate = computed(() => !props.busy && validSeed.value);
const canFreeze = computed(
  () => !props.busy && props.itemsReady && props.total !== null && props.dataset?.state === 'DRAFT' && props.total > 0
);
const canStart = computed(
  () =>
    !props.busy &&
    !props.runLoading &&
    !props.capabilityLoading &&
    !runHasActiveState.value &&
    props.dataset?.state === 'FROZEN' &&
    selectedCapability.value?.capability.available === true &&
    selectedProfile.value !== null &&
    (!faultSelected.value || props.demoAvailable)
);

const faultPlan = computed<StartSelection['fault_plan']>(() =>
  faultSelected.value && props.demoAvailable ? 'first-amount-plus-one' : null
);

const runDatasetMatches = computed(() => {
  const dataset = props.dataset;
  const runSummary = props.runView?.summary;
  return (
    dataset?.state === 'FROZEN' &&
    dataset.dataset_digest !== null &&
    runSummary !== undefined &&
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

const pagination = computed(() => ({
  page: props.page,
  pageSize: 50,
  itemCount: props.total ?? 0,
  showSizePicker: false,
  onUpdatePage: (nextPage: number) => emit('page', nextPage)
}));

const summary = computed(() => props.runView?.summary ?? null);
const summaryConfig = computed(() => summary.value?.config ?? null);
const confirmedCount = computed(() => {
  const counts = summary.value?.counts;
  if (!counts) return null;
  return counts.accepted + counts.rejected;
});
const confirmedPercent = computed(() => {
  const counts = summary.value?.counts;
  if (!counts || counts.total === 0 || confirmedCount.value === null) return null;
  return Math.min(100, (confirmedCount.value / counts.total) * 100);
});

const columns = computed<DataTableColumns<PaymentTableRow>>(() => [
  {
    title: '指令编号',
    key: 'payment_id',
    width: 150,
    ellipsis: { tooltip: true },
    render: row => h('span', { class: 'mono-text' }, row.payment_id)
  },
  {
    title: '付款方 / 收款方',
    key: 'counterparties',
    ellipsis: { tooltip: true },
    render: row =>
      h('div', { class: 'counterparty-cell' }, [
        h('span', { class: 'counterparty-main' }, row.payer_id),
        h('span', { class: 'counterparty-sub' }, `→ ${row.payee_id}`)
      ])
  },
  {
    title: '金额',
    key: 'amount_fen',
    width: 126,
    align: 'right',
    render: row => h('span', { class: 'mono-text' }, formatAmount(row.amount_fen))
  },
  {
    title: '用途',
    key: 'purpose',
    ellipsis: { tooltip: true },
    render: row => row.purpose
  },
  {
    title: '本轮结果',
    key: 'result',
    width: 150,
    render: row => {
      const status = itemStatus(row.result);
      return h('div', { class: 'result-cell' }, [
        h(NTag, { size: 'small', type: status.type }, { default: () => status.label }),
        status.reason ? h('span', { class: 'counterparty-sub' }, `原因：${status.reason}`) : null
      ]);
    }
  }
]);

function formatAmount(amountFen: number): string {
  return `¥${(amountFen / 100).toFixed(2)}`;
}

function itemStatus(result: PaymentTableRow['result']): {
  label: string;
  type: 'default' | 'success' | 'warning' | 'error' | 'info';
  reason: string | null;
} {
  if (!result) return { label: '暂无本轮结果', type: 'default', reason: null };

  const labels: Record<typeof result.state, string> = {
    PENDING: '处理中',
    ACCEPTED: '指令已受理',
    REJECTED: '验签拒绝',
    NOT_SENT: '未发送',
    UNKNOWN: '结果待确认'
  };
  const types: Record<typeof result.state, 'default' | 'success' | 'warning' | 'error' | 'info'> = {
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

function formatObserved(value: number | null, unit: string, reason: string | null): string {
  if (value === null) return `未采集 · ${reason ?? '未提供原因'}`;
  return `${value.toLocaleString()} ${unit}`;
}

function formatTiming(
  key: 'batch_elapsed_ms' | 'native_wall_ms' | 'sign_compute_ns' | 'verify_compute_ns' | 'tls_phase_observed_ms'
): string {
  const result = props.runView?.result;
  if (!result) return '未采集 · 暂无结果对象';

  const value = result.timings[key];
  const unit = key.endsWith('_ns') ? 'ns' : 'ms';
  return formatObserved(value, unit, result.timings.reason_codes[key]);
}

function formatThroughput(): string {
  const result = props.runView?.result;
  if (!result) return '未采集 · 暂无结果对象';
  return formatObserved(result.accepted_throughput, '笔/秒', result.throughput_reason_code);
}

function formatAlgorithm(): string {
  const algorithm = summaryConfig.value?.algorithm;
  if (!algorithm) return '未采集';
  return `${algorithm.algorithm_id} / ${algorithm.parameter_set_id} / ${algorithm.implementation_id}`;
}

function stateLabel(state: NonNullable<RunView['summary']>['state']): string {
  const labels: Record<typeof state, string> = {
    QUEUED: '排队中',
    PREFLIGHT: '预检中',
    PREPARING: '准备中',
    RUNNING: '运行中',
    FINALIZING: '整理结果中',
    COMPLETED: '已完成',
    COMPLETED_WITH_REJECTIONS: '存在验签拒绝',
    FAILED: '运行失败',
    CANCELLED: '已取消',
    RECOVERY_REQUIRED: '结果待确认'
  };
  return labels[state];
}

function emitGenerate(): void {
  if (props.busy || !validSeed.value || seed.value === null) return;
  emit('generate', generationCount.value, seed.value);
}

function emitFreeze(): void {
  if (!canFreeze.value) return;
  emit('freeze');
}

function emitStart(): void {
  const capability = selectedCapability.value;
  const profile = selectedProfile.value;
  if (!canStart.value || !capability || !profile) return;

  emit('start', {
    algorithm: {
      algorithm_id: capability.capability.algorithm_id,
      parameter_set_id: capability.capability.parameter_set_id,
      implementation_id: capability.capability.implementation_id
    },
    tls_profile_id: profile.id,
    packet_size: 100,
    fault_plan: faultPlan.value
  });
}

function emitCancel(): void {
  const runId = summary.value?.run_id;
  if (props.busy || props.runView?.displayMode !== 'realtime' || !runHasActiveState.value || !runId) return;
  emit('cancel', runId);
}

function emitRefresh(): void {
  if (props.refreshing) return;
  emit('refresh');
}
</script>

<template>
  <main class="payment-workbench">
    <header class="page-header">
      <div class="page-heading">
        <div class="eyebrow">PQC · 实验控制台</div>
        <h1>模拟付款指令工作台</h1>
        <p>生成并冻结模拟批次，选择付款签名能力与独立 TLS Profile，再查看真实受理结果。</p>
      </div>
      <div class="header-status">
        <NTag :type="dataset?.state === 'FROZEN' ? 'success' : 'default'" size="small">
          {{ dataset?.state === 'FROZEN' ? '批次已冻结' : dataset ? '批次待冻结' : '尚无批次' }}
        </NTag>
        <NTag v-if="runView" :type="runView.displayMode === 'history' ? 'warning' : 'info'" size="small">
          {{ runView.displayMode === 'history' ? '历史结果' : '实时运行' }}
        </NTag>
        <NButton
          data-testid="pqc-payment-refresh"
          size="small"
          :loading="refreshing"
          :disabled="refreshing"
          @click="emitRefresh"
        >
          刷新
        </NButton>
      </div>
    </header>

    <NAlert v-if="error" class="error-banner" type="error" :show-icon="true">
      {{ error }}
    </NAlert>

    <section class="top-grid">
      <div class="control-column">
        <NCard :bordered="false" class="surface-card" size="small">
          <template #header>
            <div class="card-heading">
              <span class="card-index">01</span>
              <div>
                <h2>准备模拟批次</h2>
                <p>使用固定种子可复现业务数据；数据生成不代表真实资金交易。</p>
              </div>
            </div>
          </template>

          <div class="batch-controls">
            <div class="field-block count-field">
              <label>生成笔数</label>
              <NRadioGroup
                v-model:value="generationCount"
                data-testid="pqc-payment-generation-count"
                size="small"
                :disabled="busy"
              >
                <NRadioButton :value="1">1 笔</NRadioButton>
                <NRadioButton :value="100">100 笔</NRadioButton>
                <NRadioButton :value="1000">1,000 笔</NRadioButton>
              </NRadioGroup>
            </div>
            <div class="field-block seed-field">
              <label for="business-seed">业务种子（uint32）</label>
              <NInputNumber
                id="business-seed"
                v-model:value="seed"
                data-testid="pqc-payment-seed"
                :min="0"
                :max="4294967295"
                :precision="0"
                :show-button="false"
                :disabled="busy"
                placeholder="请输入种子"
                size="small"
              />
            </div>
            <NButton
              data-testid="pqc-payment-generate"
              type="primary"
              :disabled="!canGenerate"
              :loading="busy && !error"
              @click="emitGenerate"
            >
              生成模拟指令
            </NButton>
          </div>

          <div class="dataset-strip">
            <div class="dataset-identity">
              <span class="meta-label">当前 Dataset</span>
              <span v-if="dataset" class="mono-text">{{ dataset.dataset_id }}</span>
              <span v-else class="muted-text">尚未生成</span>
            </div>
            <div class="dataset-identity compact-identity">
              <span class="meta-label">记录数</span>
              <strong>{{ total === null ? '尚未加载' : total.toLocaleString() }}</strong>
            </div>
            <NButton
              data-testid="pqc-payment-freeze"
              size="small"
              :disabled="!canFreeze"
              :loading="busy && !error"
              @click="emitFreeze"
            >
              冻结批次
            </NButton>
          </div>
        </NCard>

        <NCard :bordered="false" class="surface-card capability-card" size="small">
          <template #header>
            <div class="card-heading">
              <span class="card-index">02</span>
              <div>
                <h2>选择实验能力</h2>
                <p>付款签名与 TLS Profile 分别选择，算法选项来自当前能力记录。</p>
              </div>
            </div>
          </template>

          <div class="selection-grid">
            <div class="field-block">
              <label>付款签名实现</label>
              <NSelect
                v-model:value="selectedCapabilityKey"
                data-testid="pqc-payment-signature-selector"
                :options="signatureOptions"
                :loading="capabilityLoading"
                :disabled="busy || capabilityLoading || signatureOptions.length === 0"
                size="small"
                filterable
                placeholder="选择可用的签名三元组"
              />
              <div v-if="selectedCapability" class="selection-note">
                请求实现：{{ selectedCapability.capability.requested_implementation }}
                <span>·</span>
                实际实现：{{ selectedCapability.capability.actual_implementation }}
              </div>
              <NAlert
                v-else-if="!capabilityLoading && signatureOptions.length === 0"
                class="inline-alert"
                type="warning"
                :show-icon="false"
              >
                暂无签名能力记录。KEM 能力不会显示在付款签名选项中。
              </NAlert>
            </div>

            <div class="field-block">
              <label>TLS Profile</label>
              <NSelect
                v-model:value="selectedProfileId"
                data-testid="pqc-payment-tls-profile-selector"
                :options="
                  profiles.map(profile => ({
                    label: `${profile.id} · TLS ${profile.tls_version} / ${profile.expected_group}`,
                    value: profile.id
                  }))
                "
                :disabled="busy || profiles.length === 0"
                size="small"
                placeholder="选择 TLS Profile"
              />
              <div v-if="selectedProfile" class="selection-note">
                TLS {{ selectedProfile.tls_version }}
                <span>·</span>
                预期组 {{ selectedProfile.expected_group }}
              </div>
              <div v-else-if="profiles.length === 0" class="selection-note">尚无可选 Profile</div>
            </div>
          </div>

          <div class="demo-row">
            <div class="demo-copy">
              <strong>受控篡改演示</strong>
              <span>仅在支持 DEMO_MODE 时可选；会修改已签名传输副本金额 +1 分，不改冻结 Dataset。</span>
            </div>
            <NCheckbox
              v-model:checked="faultSelected"
              :disabled="busy || !demoAvailable"
              aria-label="选择固定首笔金额增加一分的演示故障"
            >
              {{ demoAvailable ? '选择固定故障' : '当前不可用' }}
            </NCheckbox>
          </div>
          <div class="start-row">
            <span class="packet-note">固定包大小：100 笔 · 顺序执行</span>
            <NButton
              data-testid="pqc-payment-start"
              type="primary"
              :disabled="!canStart"
              :loading="busy && !error"
              @click="emitStart"
            >
              开始实验
            </NButton>
            <NButton
              v-if="runView?.displayMode === 'realtime' && runHasActiveState"
              data-testid="pqc-payment-cancel"
              type="warning"
              :disabled="!canCancel"
              :loading="busy && !error"
              @click="emitCancel"
            >
              取消运行
            </NButton>
          </div>
        </NCard>
      </div>

      <aside class="result-column">
        <NCard :bordered="false" class="surface-card summary-card" size="small">
          <template #header>
            <div class="summary-heading">
              <div>
                <div class="eyebrow">当前 Run</div>
                <h2 data-testid="pqc-current-run-state">{{ summary ? stateLabel(summary.state) : '尚无运行结果' }}</h2>
              </div>
              <NTag v-if="runView" :type="runView.displayMode === 'history' ? 'warning' : 'info'" size="small">
                {{ runView.displayMode === 'history' ? '历史' : '实时' }}
              </NTag>
            </div>
          </template>

          <template v-if="summary">
            <div class="run-identity">
              <span class="meta-label">Run ID</span>
              <span class="mono-text">{{ summary.run_id }}</span>
            </div>
            <div class="metric-grid">
              <div class="metric-tile accepted-metric">
                <span>指令已受理</span>
                <strong>{{ summary.counts.accepted.toLocaleString() }}</strong>
              </div>
              <div class="metric-tile rejected-metric">
                <span>验签拒绝</span>
                <strong>{{ summary.counts.rejected.toLocaleString() }}</strong>
              </div>
              <div class="metric-tile">
                <span>未发送</span>
                <strong>{{ summary.counts.not_sent.toLocaleString() }}</strong>
              </div>
              <div class="metric-tile warning-metric">
                <span>结果待确认</span>
                <strong>{{ summary.counts.unknown.toLocaleString() }}</strong>
              </div>
              <div class="metric-tile">
                <span>尚待处理</span>
                <strong>{{ summary.counts.pending.toLocaleString() }}</strong>
              </div>
            </div>
            <div v-if="confirmedPercent !== null" class="progress-block">
              <div class="progress-label">
                <span>已确认受理或拒绝</span>
                <span>{{ confirmedCount?.toLocaleString() }} / {{ summary.counts.total.toLocaleString() }}</span>
              </div>
              <NProgress :percentage="confirmedPercent" :show-indicator="false" :height="6" />
            </div>
            <div class="config-list">
              <div>
                <span>付款签名</span>
                <strong>{{ formatAlgorithm() }}</strong>
              </div>
              <div>
                <span>TLS Profile</span>
                <strong>{{ summary.config.tls_profile_id }}</strong>
              </div>
              <div>
                <span>包大小</span>
                <strong>{{ summary.config.packet_size }} 笔</strong>
              </div>
            </div>
          </template>
          <NEmpty v-else description="运行后会显示状态与真实计数" size="small" />
        </NCard>

        <NCard data-testid="pqc-technical-details" :bordered="false" class="surface-card timing-card" size="small">
          <template #header>
            <div class="card-heading compact-heading">
              <div>
                <h2>技术详情 · 计时与吞吐</h2>
                <p>只读已保存的 RunResult；缺测保留原因。</p>
              </div>
            </div>
          </template>
          <div class="observation-list">
            <div>
              <span>整批耗时</span>
              <strong>{{ formatTiming('batch_elapsed_ms') }}</strong>
            </div>
            <div>
              <span>已受理吞吐</span>
              <strong>{{ formatThroughput() }}</strong>
            </div>
            <div>
              <span>原生进程耗时</span>
              <strong>{{ formatTiming('native_wall_ms') }}</strong>
            </div>
            <div>
              <span>签名 / 验签</span>
              <strong>{{ formatTiming('sign_compute_ns') }} / {{ formatTiming('verify_compute_ns') }}</strong>
            </div>
            <div>
              <span>TLS 阶段观测</span>
              <strong>{{ formatTiming('tls_phase_observed_ms') }}</strong>
            </div>
          </div>
        </NCard>
      </aside>
    </section>

    <NCard :bordered="false" class="surface-card table-card" size="small">
      <template #header>
        <div class="table-heading">
          <div>
            <h2>模拟付款指令</h2>
            <p>第 {{ page }} 页 · 固定每页 50 笔 · 展示当前页明细与对应 RunView.items</p>
          </div>
          <div class="table-tags">
            <NTag size="small" :bordered="false">
              共 {{ total === null ? '尚未加载' : `${total.toLocaleString()} 笔` }}
            </NTag>
            <NTag v-if="dataset" :type="dataset.state === 'FROZEN' ? 'success' : 'default'" size="small">
              {{ dataset.state === 'FROZEN' ? '已冻结' : '待冻结' }}
            </NTag>
          </div>
        </div>
      </template>
      <NAlert
        v-if="runView && dataset && !runDatasetMatches"
        class="dataset-binding-alert"
        type="warning"
        :show-icon="false"
      >
        当前 Run 与所选 Dataset 的 ID 或冻结摘要不匹配，暂不关联这轮逐笔结果。
      </NAlert>
      <div data-testid="pqc-payment-pagination-50" class="table-container">
        <NDataTable
          :remote="true"
          :columns="columns"
          :data="rows"
          :pagination="itemsReady ? pagination : false"
          :loading="!itemsReady"
          :row-key="row => row.payment_id"
          :max-height="280"
          size="small"
          :bordered="false"
        >
          <template #empty>
            <NEmpty :description="itemsReady ? '暂无模拟付款指令' : '明细尚未加载'" size="small" />
          </template>
        </NDataTable>
      </div>
    </NCard>
  </main>
</template>

<style scoped>
.payment-workbench {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  gap: 12px;
  overflow: auto;
  padding: 16px;
  background: var(--n-color-embedded);
}

.page-header,
.header-status,
.card-heading,
.summary-heading,
.dataset-strip,
.dataset-identity,
.batch-controls,
.demo-row,
.start-row,
.table-heading,
.table-tags,
.progress-label {
  display: flex;
  align-items: center;
}

.page-header,
.table-heading {
  justify-content: space-between;
  gap: 16px;
}

.page-heading h1,
.card-heading h2,
.summary-heading h2,
.table-heading h2 {
  margin: 0;
  color: var(--n-text-color);
}

.page-heading h1 {
  font-size: 20px;
  font-weight: 650;
  letter-spacing: -0.02em;
}
.card-heading h2,
.summary-heading h2,
.table-heading h2 {
  font-size: 14px;
  font-weight: 650;
}
.page-heading p,
.card-heading p,
.table-heading p,
.compact-heading p {
  margin: 4px 0 0;
  color: var(--n-text-color-3);
  font-size: 12px;
  line-height: 1.45;
}

.eyebrow,
.meta-label {
  color: var(--n-text-color-3);
  font-size: 10px;
  font-weight: 650;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.header-status,
.table-tags {
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}
.error-banner {
  flex: none;
}
.dataset-binding-alert {
  margin-bottom: 10px;
}
.top-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(0, 0.85fr);
  align-items: start;
  gap: 12px;
}
.control-column,
.result-column {
  display: grid;
  min-width: 0;
  gap: 12px;
}
.surface-card {
  border-radius: 12px;
  box-shadow: 0 5px 22px rgb(22 34 51 / 4%);
}
.card-heading {
  gap: 10px;
}
.card-heading > div {
  min-width: 0;
}
.card-index {
  display: grid;
  width: 28px;
  height: 28px;
  flex: none;
  place-items: center;
  border-radius: 8px;
  background: var(--n-color-target);
  color: var(--n-primary-color);
  font-size: 11px;
  font-weight: 700;
}

.batch-controls {
  flex-wrap: wrap;
  gap: 10px;
}
.field-block {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
}
.field-block label {
  color: var(--n-text-color-2);
  font-size: 11px;
  font-weight: 600;
}
.count-field {
  flex: 1 1 210px;
}
.seed-field {
  flex: 1 1 150px;
  max-width: 220px;
}
.batch-controls > .n-button {
  align-self: flex-end;
}
.dataset-strip {
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--n-divider-color);
}
.dataset-identity {
  min-width: 0;
  flex: 1 1 180px;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}
.compact-identity {
  flex: 0 1 75px;
}
.mono-text {
  overflow: hidden;
  max-width: 100%;
  color: var(--n-text-color-2);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.muted-text,
.selection-note,
.packet-note {
  color: var(--n-text-color-3);
  font-size: 11px;
}

.selection-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.selection-note {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}
.inline-alert {
  margin-top: 8px;
}
.demo-row {
  justify-content: space-between;
  gap: 12px;
  margin-top: 14px;
  padding: 10px 12px;
  border: 1px solid var(--n-divider-color);
  border-radius: 9px;
  background: var(--n-color-embedded);
}
.demo-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
}
.demo-copy strong {
  font-size: 11px;
}
.demo-copy span {
  color: var(--n-text-color-3);
  font-size: 10px;
  line-height: 1.4;
}
.start-row {
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}
.packet-note {
  margin-right: auto;
}

.summary-heading {
  justify-content: space-between;
  gap: 8px;
}
.summary-heading .eyebrow {
  margin-bottom: 3px;
}
.run-identity {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
  margin-bottom: 12px;
}
.metric-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.metric-tile {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 4px;
  padding: 10px 11px;
  border-radius: 9px;
  background: var(--n-color-embedded);
}
.metric-tile span {
  color: var(--n-text-color-3);
  font-size: 10px;
}
.metric-tile strong {
  color: var(--n-text-color);
  font-size: 19px;
  font-variant-numeric: tabular-nums;
  line-height: 1;
}
.accepted-metric strong {
  color: var(--n-success-color);
}
.rejected-metric strong {
  color: var(--n-error-color);
}
.warning-metric strong {
  color: var(--n-warning-color);
}
.progress-block {
  margin-top: 12px;
}
.progress-label {
  justify-content: space-between;
  margin-bottom: 5px;
  color: var(--n-text-color-3);
  font-size: 10px;
}
.config-list,
.observation-list {
  display: grid;
  gap: 8px;
  margin-top: 12px;
}
.config-list > div,
.observation-list > div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 10px;
}
.config-list span,
.observation-list span {
  flex: none;
  color: var(--n-text-color-3);
}
.config-list strong,
.observation-list strong {
  min-width: 0;
  color: var(--n-text-color-2);
  font-size: 10px;
  font-weight: 550;
  text-align: right;
  overflow-wrap: anywhere;
}
.observation-list strong {
  max-width: 72%;
}
.compact-heading {
  align-items: flex-start;
}
.table-card {
  min-height: 260px;
}
.table-container {
  min-width: 0;
}
.table-heading > div:first-child {
  min-width: 0;
}

@media (max-width: 1080px) {
  .top-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .result-column {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    align-items: start;
  }
}

@media (max-width: 680px) {
  .payment-workbench {
    gap: 10px;
    padding: 10px;
  }
  .page-header {
    align-items: flex-start;
    flex-direction: column;
    gap: 8px;
  }
  .header-status {
    justify-content: flex-start;
  }
  .selection-grid,
  .result-column {
    grid-template-columns: minmax(0, 1fr);
  }
  .seed-field {
    max-width: none;
  }
  .demo-row {
    align-items: flex-start;
    flex-direction: column;
  }
  .packet-note {
    width: 100%;
  }
  .table-heading {
    align-items: flex-start;
    flex-direction: column;
    gap: 8px;
  }
  .table-tags {
    justify-content: flex-start;
  }
}

@media (max-height: 760px) and (min-width: 1081px) {
  .payment-workbench {
    gap: 8px;
    padding-block: 10px;
  }
  .control-column,
  .result-column {
    gap: 8px;
  }
  .top-grid {
    gap: 8px;
  }
  .table-card {
    min-height: 220px;
  }
}
</style>
