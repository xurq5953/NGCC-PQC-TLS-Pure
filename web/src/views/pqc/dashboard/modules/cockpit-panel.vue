<script setup lang="ts">
import { computed } from 'vue';
import type { EventType, ReasonCode, RunEvent, RunState } from '@/service/pqc/generated/contracts';
import type { ComparedRun, RunSummary, RunView } from '@/service/pqc/types';
import AcceptanceCurve from './acceptance-curve.vue';
import ComparisonPanel from './comparison-panel.vue';
import ProcessingChain from './processing-chain.vue';

defineOptions({ name: 'PqcCockpit' });

interface Props {
  readOnly?: boolean;
  runView: RunView | null;
  recentRuns: RunSummary[];
  comparisons: ComparedRun[];
  busy: boolean;
  error: string | null;
}

const props = defineProps<Props>();

const emit = defineEmits<{
  'open-run': [runId: RunSummary['run_id']];
  refresh: [];
  cancel: [runId: RunSummary['run_id']];
}>();

const RUN_STATE_META: Record<RunState, { label: string; type: 'default' | 'info' | 'primary' | 'warning' | 'error' }> =
  {
    QUEUED: { label: '等待执行', type: 'info' },
    PREFLIGHT: { label: '运行预检', type: 'info' },
    PREPARING: { label: '准备中', type: 'info' },
    RUNNING: { label: '处理中', type: 'primary' },
    FINALIZING: { label: '汇总中', type: 'primary' },
    COMPLETED: { label: '已完成', type: 'default' },
    COMPLETED_WITH_REJECTIONS: { label: '已完成 · 含拒绝', type: 'warning' },
    FAILED: { label: '失败', type: 'error' },
    CANCELLED: { label: '已取消', type: 'default' },
    RECOVERY_REQUIRED: { label: '需要恢复确认', type: 'warning' }
  };

const EVENT_LABELS: Record<EventType, string> = {
  STATE_CHANGED: '状态变更',
  PACKET_SENT: '付款包已发送',
  ITEM_RESULT: '指令结果',
  ATTEMPT_RESULT: '请求结果',
  CANCEL_REQUESTED: '取消请求',
  RECOVERY_REQUIRED: '需要恢复确认',
  FINAL_RESULT: '最终结果',
  ERROR: '运行错误'
};

const ACTIVE_STATES = new Set<RunState>(['QUEUED', 'PREFLIGHT', 'PREPARING', 'RUNNING', 'FINALIZING']);
const run = computed(() => props.runView?.summary ?? null);
const result = computed(() => props.runView?.result ?? null);
const isActive = computed(() => Boolean(run.value && ACTIVE_STATES.has(run.value.state)));
const isCancellable = computed(() =>
  Boolean(
    !props.readOnly && props.runView?.displayMode === 'realtime' && run.value && ACTIVE_STATES.has(run.value.state)
  )
);
const confirmedCount = computed(() => (run.value ? run.value.counts.accepted + run.value.counts.rejected : null));

const partition = computed(() => {
  const counts = run.value?.counts;
  if (!counts) return [];
  return [
    { key: 'accepted', label: '指令已受理', value: counts.accepted, color: 'var(--success-color)' },
    { key: 'rejected', label: '验签拒绝', value: counts.rejected, color: 'var(--error-color)' },
    { key: 'pending', label: '处理中', value: counts.pending, color: 'var(--primary-color)' },
    { key: 'unknown', label: '结果待确认', value: counts.unknown, color: 'var(--warning-color)' },
    { key: 'not-sent', label: '未发送', value: counts.not_sent, color: 'var(--text-color-3)' }
  ];
});

const partitionTotal = computed(() => partition.value.reduce((sum, item) => sum + item.value, 0));
const partitionMismatch = computed(() => Boolean(run.value && partitionTotal.value !== run.value.counts.total));
const activeEvents = computed(() => {
  const runId = run.value?.run_id;
  if (!runId) return [];
  return (props.runView?.events ?? [])
    .filter(event => event.run_id === runId)
    .slice()
    .sort((left, right) => left.seq - right.seq)
    .slice(-5)
    .reverse();
});

function formatCount(value: number): string {
  return value.toLocaleString();
}

function formatObserved(
  value: number | null,
  unit: string,
  reason: ReasonCode | null | undefined,
  waiting: string
): string {
  if (value === null) return `未采集 · ${reason ?? waiting}`;
  return `${value.toLocaleString()} ${unit}`;
}

function eventDetail(event: RunEvent): string {
  if (event.item_result) {
    const state = event.item_result.state;
    const labels: Record<typeof state, string> = {
      PENDING: '处理中',
      ACCEPTED: '指令已受理',
      REJECTED: '验签拒绝',
      NOT_SENT: '未发送',
      UNKNOWN: '结果待确认'
    };
    return `${event.payment_id ?? event.item_result.payment_id} · ${labels[state]}`;
  }
  if (event.state) return RUN_STATE_META[event.state].label;
  return event.reason_code ?? '原因未提供';
}

function cancelCurrentRun(): void {
  const view = props.runView;
  if (view?.displayMode !== 'realtime' || !run.value || !ACTIVE_STATES.has(run.value.state)) return;
  emit('cancel', run.value.run_id);
}
</script>

<template>
  <main class="pqc-cockpit" data-testid="pqc-cockpit">
    <header class="cockpit-header">
      <div class="cockpit-heading">
        <div class="eyebrow">PQC · RUN MONITOR</div>
        <div class="title-line">
          <h1>批量付款指令驾驶舱</h1>
          <NTag v-if="run" :type="RUN_STATE_META[run.state].type" size="small" round>
            {{ RUN_STATE_META[run.state].label }}
          </NTag>
          <NTag v-if="runView" data-testid="pqc-view-mode" size="small" round :bordered="false">
            {{ runView.displayMode === 'history' ? '历史查看' : '实时视图' }}
          </NTag>
        </div>
        <div class="run-id-line">
          <span v-if="run" :title="run.run_id">Run {{ run.run_id }}</span>
          <span v-else>尚无当前 Run</span>
          <span v-if="run" class="separator-dot">·</span>
          <span v-if="run">{{ run.counts.total.toLocaleString() }} 条模拟付款指令</span>
        </div>
      </div>
      <div class="header-actions">
        <NButton
          data-testid="pqc-action-refresh"
          size="small"
          :loading="busy"
          :disabled="busy"
          @click="emit('refresh')"
        >
          <template #icon><icon-ic-round-refresh /></template>
          刷新
        </NButton>
        <NButton
          v-if="runView?.displayMode === 'realtime'"
          data-testid="pqc-action-cancel-run"
          size="small"
          type="warning"
          :disabled="busy || !isCancellable"
          :loading="busy && isCancellable"
          @click="cancelCurrentRun"
        >
          取消运行
        </NButton>
      </div>
    </header>

    <NAlert v-if="error" type="error" title="数据或接口错误" class="error-alert">
      {{ error }}
    </NAlert>
    <NAlert v-if="result?.error" type="error" title="Run 执行错误" class="error-alert">
      {{ result.error.error_code }}：{{ result.error.message }}
    </NAlert>

    <section class="metric-grid" aria-label="当前 Run 关键指标">
      <NCard data-testid="pqc-metric-accepted" :bordered="false" size="small" class="metric-card metric-card--accepted">
        <div class="metric-label">指令已受理</div>
        <div class="metric-value">{{ run ? formatCount(run.counts.accepted) : '—' }}</div>
        <div class="metric-foot">唯一受理记录</div>
      </NCard>
      <NCard data-testid="pqc-metric-rejected" :bordered="false" size="small" class="metric-card metric-card--rejected">
        <div class="metric-label">验签拒绝</div>
        <div class="metric-value">{{ run ? formatCount(run.counts.rejected) : '—' }}</div>
        <div class="metric-foot">逐笔验签拒绝</div>
      </NCard>
      <NCard
        data-testid="pqc-metric-result-unknown"
        :bordered="false"
        size="small"
        class="metric-card metric-card--pending"
      >
        <div class="metric-label">结果待确认</div>
        <div class="metric-value">{{ run ? formatCount(run.counts.unknown) : '—' }}</div>
        <div class="metric-foot">{{ run ? `处理中 ${formatCount(run.counts.pending)}` : '等待当前 Run 数据' }}</div>
      </NCard>
      <NCard
        data-testid="pqc-metric-batch-duration"
        :bordered="false"
        size="small"
        class="metric-card metric-card--duration"
      >
        <div class="metric-label">批次耗时</div>
        <div class="metric-value metric-value--duration">
          {{
            formatObserved(
              result?.timings.batch_elapsed_ms ?? null,
              'ms',
              result?.timings.reason_codes.batch_elapsed_ms,
              '等待已提交的 RunResult'
            )
          }}
        </div>
        <div class="metric-foot">只显示 RunResult 中的端到端观测</div>
      </NCard>
    </section>

    <NCard :bordered="false" size="small" class="partition-card card-wrapper">
      <div class="section-heading">
        <div>
          <h2>处理进度分区</h2>
          <p v-if="run">
            已确认 {{ formatCount(confirmedCount ?? 0) }}（受理 + 拒绝） · 分类合计
            {{ partitionTotal.toLocaleString() }} / 总数 {{ run.counts.total.toLocaleString() }}
          </p>
          <p v-else>等待 Run 计数</p>
        </div>
        <NTag v-if="partitionMismatch" type="warning" size="small">计数待核对</NTag>
      </div>
      <div v-if="run && partitionTotal > 0" class="partition-bar" role="img" aria-label="付款指令状态数量分区">
        <span
          v-for="item in partition"
          v-show="item.value > 0"
          :key="item.key"
          class="partition-segment"
          :style="{ flexBasis: `${(item.value / partitionTotal) * 100}%`, backgroundColor: item.color }"
          :title="`${item.label}: ${formatCount(item.value)}`"
        />
      </div>
      <NEmpty v-else description="当前没有可展示的 Run 计数" size="small" />
      <div v-if="run" class="partition-legend">
        <div v-for="item in partition" :key="item.key" class="partition-legend-item">
          <span class="legend-dot" :style="{ backgroundColor: item.color }" />
          <span>{{ item.label }}</span>
          <strong>{{ formatCount(item.value) }}</strong>
        </div>
      </div>
    </NCard>

    <section class="main-grid">
      <AcceptanceCurve
        :has-run="Boolean(runView)"
        :active="isActive"
        :points="runView?.acceptanceCurve ?? []"
        :throughput="result?.accepted_throughput ?? null"
        :throughput-reason="result?.throughput_reason_code ?? null"
      />
      <ProcessingChain :run-view="runView" />
    </section>

    <section class="lower-grid">
      <ComparisonPanel :comparisons="comparisons" :read-only="readOnly" @open-run="emit('open-run', $event)" />

      <NCard :bordered="false" size="small" class="card-wrapper event-card">
        <div class="section-heading">
          <div>
            <h2>当前 Run 事件</h2>
            <p>只展示与当前 run_id 匹配的事件</p>
          </div>
          <NTag size="small" :bordered="false">{{ activeEvents.length }} 条</NTag>
        </div>
        <div v-if="activeEvents.length" class="event-list">
          <div v-for="event in activeEvents" :key="`${event.run_id}:${event.seq}`" class="event-row">
            <span class="event-seq">#{{ event.seq }}</span>
            <div class="event-copy">
              <strong>{{ EVENT_LABELS[event.event_type] }}</strong>
              <span>{{ eventDetail(event) }}</span>
            </div>
            <NTag v-if="event.reason_code" size="small" :type="event.event_type === 'ERROR' ? 'error' : 'default'">
              {{ event.reason_code }}
            </NTag>
          </div>
        </div>
        <NEmpty v-else description="当前 Run 暂无事件" size="small" />
      </NCard>

      <NCard :bordered="false" size="small" class="card-wrapper recent-card">
        <div class="section-heading">
          <div>
            <h2>最近运行</h2>
            <p>列表只展示 Run summary；打开后再读取完整结果</p>
          </div>
          <NTag size="small" :bordered="false">{{ recentRuns.length }}</NTag>
        </div>
        <div v-if="recentRuns.length" class="recent-list">
          <div v-for="recent in recentRuns" :key="recent.run_id" class="recent-row">
            <div class="recent-copy">
              <strong :title="recent.run_id">{{ recent.run_id }}</strong>
              <span>
                {{ RUN_STATE_META[recent.state].label }} · 受理 {{ formatCount(recent.counts.accepted) }} · 拒绝
                {{ formatCount(recent.counts.rejected) }} · 待确认 {{ formatCount(recent.counts.unknown) }} · 未发送
                {{ formatCount(recent.counts.not_sent) }} / {{ formatCount(recent.counts.total) }}
              </span>
            </div>
            <NButton
              data-testid="pqc-action-open-run"
              size="tiny"
              quaternary
              type="primary"
              :data-run-id="recent.run_id"
              @click="emit('open-run', recent.run_id)"
            >
              打开
            </NButton>
          </div>
        </div>
        <NEmpty v-else description="暂无历史 Run" size="small" />
      </NCard>
    </section>
  </main>
</template>

<style scoped>
.pqc-cockpit {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  padding: 16px;
}
.cockpit-header,
.title-line,
.header-actions,
.section-heading,
.partition-legend-item,
.event-row,
.recent-row {
  display: flex;
  align-items: center;
}
.cockpit-header,
.section-heading {
  justify-content: space-between;
  gap: 12px;
}
.cockpit-header {
  min-height: 58px;
}
.cockpit-heading,
.event-copy,
.recent-copy {
  min-width: 0;
}
.eyebrow {
  color: var(--primary-color);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.14em;
}
.title-line {
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 2px;
}
h1,
h2,
p {
  margin: 0;
}
h1 {
  font-size: 20px;
  font-weight: 700;
  line-height: 1.25;
}
h2 {
  font-size: 14px;
  font-weight: 650;
}
.run-id-line,
.section-heading p,
.metric-foot {
  color: var(--text-color-3);
  font-size: 11px;
}
.run-id-line {
  display: flex;
  gap: 7px;
  margin-top: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.header-actions {
  flex: 0 0 auto;
  gap: 8px;
}
.error-alert {
  margin: 0;
}
.metric-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.metric-card {
  min-width: 0;
  min-height: 82px;
  border-top: 2px solid transparent;
}
.metric-card--accepted {
  border-top-color: var(--success-color);
}
.metric-card--rejected {
  border-top-color: var(--error-color);
}
.metric-card--pending {
  border-top-color: var(--warning-color);
}
.metric-card--duration {
  border-top-color: var(--primary-color);
}
.metric-label {
  color: var(--text-color-2);
  font-size: 11px;
}
.metric-value {
  overflow-wrap: anywhere;
  margin-top: 3px;
  font-size: 23px;
  font-weight: 700;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}
.metric-value--duration {
  font-size: 16px;
}
.metric-foot {
  min-height: 14px;
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.partition-card {
  min-height: 102px;
}
.section-heading {
  margin-bottom: 8px;
}
.section-heading p {
  margin-top: 2px;
}
.partition-bar {
  display: flex;
  height: 9px;
  overflow: hidden;
  border-radius: 99px;
  background: var(--divider-color);
}
.partition-segment {
  min-width: 2px;
  height: 100%;
}
.partition-legend {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  margin-top: 9px;
}
.partition-legend-item {
  min-width: 0;
  gap: 5px;
  color: var(--text-color-2);
  font-size: 10px;
  white-space: nowrap;
}
.partition-legend-item strong {
  margin-left: auto;
  color: var(--text-color-1);
  font-variant-numeric: tabular-nums;
}
.legend-dot {
  flex: 0 0 7px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.main-grid,
.lower-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(320px, 1fr);
  gap: 12px;
  align-items: stretch;
}
.event-card,
.recent-card {
  min-width: 0;
}
.event-list,
.recent-list {
  display: flex;
  flex-direction: column;
}
.event-row,
.recent-row {
  min-height: 41px;
  gap: 9px;
  border-top: 1px solid var(--divider-color);
}
.event-seq {
  flex: 0 0 40px;
  color: var(--text-color-3);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}
.event-copy,
.recent-copy {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  overflow: hidden;
  font-size: 11px;
}
.event-copy strong,
.event-copy span,
.recent-copy strong,
.recent-copy span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.event-copy span,
.recent-copy span {
  color: var(--text-color-3);
}
@media (max-width: 1100px) {
  .main-grid,
  .lower-grid {
    grid-template-columns: minmax(0, 1fr) minmax(300px, 0.9fr);
  }
}
@media (max-width: 760px) {
  .pqc-cockpit {
    padding: 12px;
  }
  .cockpit-header {
    align-items: flex-start;
  }
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .main-grid,
  .lower-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .partition-legend {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 480px) {
  .cockpit-header {
    flex-direction: column;
    align-items: stretch;
  }
  .header-actions {
    justify-content: flex-end;
  }
}
</style>
