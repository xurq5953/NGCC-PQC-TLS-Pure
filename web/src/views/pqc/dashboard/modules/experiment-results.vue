<script setup lang="ts">
import { computed, h } from 'vue';
import { NButton } from 'naive-ui';
import type { DataTableColumns } from 'naive-ui';
import type { ExperimentResultEntry } from '@/service/pqc/generated/contracts';
import { signatureKey, usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';
import { comparisonLabel } from '@/service/pqc/experiment-comparison';

const store = usePqcExperimentStore();
const emit = defineEmits<{ openRun: [id: string]; openGroup: [id: string] }>();
const terminal = new Set([
  'COMPLETED',
  'COMPLETED_WITH_REJECTIONS',
  'FAILED',
  'PARTIAL_FAILED',
  'CANCELLED',
  'PARTIAL_CANCELLED'
]);
const first = computed(() => store.results?.items[0]);
const metric = (value: number | null | undefined) =>
  value == null ? '未采集' : value.toLocaleString(undefined, { maximumFractionDigits: 4 });
const columns: DataTableColumns<ExperimentResultEntry> = [
  { title: '#', key: 'ordinal', width: 55 },
  {
    title: '批次 / 记录数 / 摘要',
    key: 'dataset',
    width: 210,
    render: row =>
      `${row.dataset.display_name} · ${row.dataset.item_count}笔 · ${row.dataset.dataset_digest?.slice(0, 12)}${row.dataset.deleted_at ? ' · 已删除' : ''}`
  },
  {
    title: '业务签名 / 安全分类',
    key: 'signature',
    width: 250,
    render: row =>
      `${signatureKey(row.signature.selection)} · ${row.signature.security_classification.label} · 实际 ${row.signature.capability.actual_implementation}`
  },
  {
    title: 'KEM / TLS 密钥建立',
    key: 'key_establishment',
    width: 250,
    render: row =>
      `${row.key_establishment.label} · ${row.key_establishment.security_classification.label} · ${row.key_establishment.tls_profile_id} · 预期 ${row.key_establishment.expected_group} · 实际 ${row.observed_groups?.join(' / ') ?? '未采集'}${row.observations_reason_code ? ' · ' + row.observations_reason_code : ''}`
  },
  {
    title: '场景 / 状态',
    key: 'state',
    width: 210,
    render: row => `${row.scenario} · ${row.run_state ?? (row.phase === 'CANCELLED' ? '未执行，已取消' : row.phase)}`
  },
  {
    title: '受理 / 拒绝 / 未知 / 未发',
    key: 'counts',
    width: 190,
    render: row =>
      row.counts
        ? `${row.counts.accepted} / ${row.counts.rejected} / ${row.counts.unknown} / ${row.counts.not_sent}`
        : '未执行'
  },
  { title: '批次耗时 ms', key: 'batch', width: 140, render: row => metric(row.result?.timings.batch_elapsed_ms) },
  { title: '受理吞吐 笔/秒', key: 'throughput', width: 140, render: row => metric(row.result?.accepted_throughput) },
  { title: '签名计算 ns', key: 'sign', width: 140, render: row => metric(row.result?.timings.sign_compute_ns) },
  { title: '验签计算 ns', key: 'verify', width: 140, render: row => metric(row.result?.timings.verify_compute_ns) },
  {
    title: 'TLS 阶段观测 ms',
    key: 'tls',
    width: 160,
    render: row => metric(row.result?.timings.tls_phase_observed_ms)
  },
  {
    title: '对照条件 / 原因',
    key: 'reason',
    width: 270,
    render: row =>
      `${first.value ? comparisonLabel(first.value, row) : ''} · ${row.materialization_error?.message ?? row.result_reason_code ?? row.result?.error?.message ?? ''}`
  },
  {
    title: '预定 Run ID / 详情',
    key: 'run',
    width: 320,
    render: row =>
      h('div', [
        h('div', row.planned_run_id),
        h(
          NButton,
          {
            'data-testid': 'pqc-group-open-run',
            'data-run-id': row.planned_run_id,
            size: 'small',
            disabled: !row.run_materialized,
            onClick: () => {
              store.selectedChildRunId = row.planned_run_id;
              emit('openRun', row.planned_run_id);
            }
          },
          { default: () => (row.run_materialized ? '打开子 Run / 握手证据' : '尚未物化') }
        )
      ])
  }
];
</script>

<template>
  <NCard title="组合实验结果" class="mb-4" data-testid="pqc-experiment-results">
    <NAlert v-if="store.groupError" type="error" class="mb-3">{{ store.groupError }}</NAlert>
    <NSpace class="mb-3">
      <NButton @click="store.loadHistory()">刷新实验历史</NButton>
      <NButton v-if="store.group" :loading="store.groupLoading" @click="store.refreshGroup()">刷新当前组</NButton>
      <NButton v-if="store.group" @click="store.reuse()">复用配置</NButton>
      <NButton
        v-if="store.group && !terminal.has(store.group.status)"
        type="warning"
        :loading="store.cancelLoading"
        @click="store.cancelGroup()"
      >
        取消剩余组合
      </NButton>
    </NSpace>
    <NCollapse class="mb-3">
      <NCollapseItem title="已保存实验组">
        <div v-for="item in store.history" :key="item.experiment_id" class="mb-2 flex items-center gap-3">
          <NButton size="small" @click="emit('openGroup', item.experiment_id)">{{ item.experiment_id }}</NButton>
          <span>{{ item.created_at }} · {{ item.case_count }} 组合 · {{ item.status }}</span>
        </div>
        <NPagination
          :page="store.historyPage"
          :page-size="20"
          :item-count="store.historyTotal"
          @update:page="store.loadHistory"
        />
      </NCollapseItem>
    </NCollapse>
    <template v-if="store.group">
      <NTag data-testid="pqc-group-status" class="mb-2">{{ store.group.status }}</NTag>
      <p class="mb-2">
        实验组 {{ store.group.experiment_id }} · {{ store.group.status }} · {{ store.group.case_count }} 个组合 /
        {{ store.group.planned_item_executions }} 笔计划处理
      </p>
      <p class="mb-3">
        待执行 {{ store.group.pending_count }} · 执行中 {{ store.group.active_count }} · 完成
        {{ store.group.completed_count }} · 验签拒绝 {{ store.group.rejected_run_count }} · 失败
        {{ store.group.failed_count }} · 取消 {{ store.group.cancelled_count }} · 待恢复
        {{ store.group.recovery_required_count }}
      </p>
      <NDataTable
        remote
        :columns="columns"
        :data="store.results?.items ?? []"
        :row-key="(row: ExperimentResultEntry) => row.case_id"
        :scroll-x="2600"
        :loading="store.groupLoading"
        :pagination="{
          page: store.resultPage,
          pageSize: 20,
          itemCount: store.group.case_count,
          onUpdatePage: store.setResultPage
        }"
      />
      <p class="mt-3 text-sm text-gray-500">
        结果按 Case 稳定分页，不受最近运行列表限制。不同摘要和故障场景分别分析；TLS 阶段观测包含协议开销，不能解释为 KEM
        计算耗时。空值保留原因。子 Run 详情展示实际协商组、完整 TLS 配置、环境与构建证据。
      </p>
    </template>
    <NEmpty v-else description="选择历史实验组，或在实验设置中提交新组" />
  </NCard>
</template>
