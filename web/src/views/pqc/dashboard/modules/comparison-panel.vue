<script setup lang="ts">
import { computed } from 'vue';
import type { RunResult } from '@/service/pqc/generated/contracts';
import type { ComparedRun } from '@/service/pqc/types';

defineOptions({ name: 'PqcRunComparisonPanel' });

interface Props {
  comparisons: ComparedRun[];
}

const props = defineProps<Props>();

const emit = defineEmits<{
  'open-run': [runId: RunResult['run_id']];
}>();

const comparison = computed(() => {
  const unique = new Map<RunResult['run_id'], ComparedRun>();
  for (const entry of props.comparisons) {
    if (!unique.has(entry.result.run_id)) unique.set(entry.result.run_id, entry);
  }
  const entries = [...unique.values()].slice(0, 2);
  const first = entries[0]?.result;
  const second = entries[1]?.result;
  if (!first || !second) return { entries, pair: null };

  const buildIdsEqual =
    first.build_ids.length > 0 && second.build_ids.length > 0 && sameValues(first.build_ids, second.build_ids);
  const tlsSnapshotEqual =
    first.config.tls_profile_id === second.config.tls_profile_id &&
    stableSnapshot(first.config.tls_profile) === stableSnapshot(second.config.tls_profile);
  const tlsChanged = !tlsSnapshotEqual;
  const checks = [
    { label: '数据集摘要', matches: first.config.dataset_digest === second.config.dataset_digest },
    { label: '生成器版本', matches: first.config.generator_version === second.config.generator_version },
    { label: '包大小', matches: first.config.packet_size === second.config.packet_size },
    { label: 'TLS Profile 冻结快照', matches: tlsSnapshotEqual },
    { label: '连接策略', matches: first.config.connection_policy === second.config.connection_policy },
    { label: '线程数', matches: first.config.threads === second.config.threads },
    { label: '计时口径', matches: first.config.timing_policy === second.config.timing_policy },
    { label: '环境摘要', matches: first.environment_digest === second.environment_digest },
    { label: '构建标识', matches: buildIdsEqual }
  ];
  const signatureChanged = !sameAlgorithm(first.config.algorithm, second.config.algorithm);
  const combinedChange = signatureChanged && tlsChanged;

  return {
    entries,
    pair: {
      checks,
      comparable: checks.every(check => check.matches),
      changedDimensions: [signatureChanged ? '付款签名配置' : null, tlsChanged ? 'TLS Profile 冻结快照' : null].filter(
        (value): value is string => value !== null
      ),
      combinedChange,
      runMarkedCombinedChange: first.combined_change || second.combined_change
    }
  };
});

function sameValues(left: string[], right: string[]): boolean {
  if (left.length !== right.length) return false;
  const leftValues = [...left].sort();
  const rightValues = [...right].sort();
  return leftValues.every((value, index) => value === rightValues[index]);
}

function stableSnapshot(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableSnapshot).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record)
      .sort()
      .map(key => `${JSON.stringify(key)}:${stableSnapshot(record[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value) ?? 'undefined';
}

function sameAlgorithm(left: RunResult['config']['algorithm'], right: RunResult['config']['algorithm']): boolean {
  return (
    left.algorithm_id === right.algorithm_id &&
    left.parameter_set_id === right.parameter_set_id &&
    left.implementation_id === right.implementation_id
  );
}

function formatValue(value: number | null, reason: string | null): string {
  return value === null ? `未采集 · ${reason ?? '原因未提供'}` : value.toLocaleString();
}
</script>

<template>
  <NCard data-testid="pqc-run-comparison" :bordered="false" size="small" class="card-wrapper comparison-card">
    <div class="section-heading">
      <div>
        <h2>最近两轮对照</h2>
        <p>只比较已加载的完整 RunResult；Run summary 不用于性能对照</p>
      </div>
      <NTag v-if="comparison.pair" :type="comparison.pair.comparable ? 'success' : 'warning'" size="small">
        {{ comparison.pair.comparable ? '工作负载可比' : '存在比较差异' }}
      </NTag>
    </div>

    <template v-if="comparison.pair">
      <NAlert v-if="!comparison.pair.comparable" type="warning" :show-icon="false" class="comparison-warning">
        这两轮不能直接归因比较：
        {{
          comparison.pair.checks
            .filter(check => !check.matches)
            .map(check => check.label)
            .join('、')
        }}
        不一致或未采集。
      </NAlert>
      <NAlert
        v-if="comparison.pair.changedDimensions.includes('TLS Profile 冻结快照')"
        type="warning"
        :show-icon="false"
        class="comparison-warning"
      >
        TLS Profile 冻结快照已变化；即使 ID 相同，也按 TLS 配置变化处理。比较覆盖协议/版本、cipher/group、端点与 CA
        引用、预期证书公钥类型、peer/hostname 验证、连接/恢复/early-data 策略及 source/build evidence。
      </NAlert>
      <NAlert
        v-if="comparison.pair.combinedChange || comparison.pair.runMarkedCombinedChange"
        type="info"
        :show-icon="false"
        class="combined-note"
      >
        {{
          comparison.pair.combinedChange
            ? '付款签名配置与 TLS Profile 冻结快照同时变化，属于组合变化，不能归因给单一算法。'
            : 'RunResult 标记了组合变化。'
        }}
      </NAlert>

      <div class="run-pair">
        <article v-for="entry in comparison.entries" :key="entry.result.run_id" class="run-column">
          <div class="run-column-heading">
            <div>
              <span class="run-mode">
                当前显示：{{ entry.displayMode === 'history' ? '历史' : '实时' }} · 保存 mode：{{ entry.result.mode }} ·
                {{ entry.result.state }}
              </span>
              <strong :title="entry.result.run_id">{{ entry.result.run_id.slice(0, 8) }}</strong>
            </div>
            <NButton
              data-testid="pqc-action-open-run"
              size="tiny"
              quaternary
              type="primary"
              :data-run-id="entry.result.run_id"
              @click="emit('open-run', entry.result.run_id)"
            >
              打开
            </NButton>
          </div>
          <dl>
            <div>
              <dt>受理吞吐</dt>
              <dd>
                {{ formatValue(entry.result.accepted_throughput, entry.result.throughput_reason_code) }}
                <template v-if="entry.result.accepted_throughput !== null">条/秒</template>
              </dd>
            </div>
            <div>
              <dt>批次耗时</dt>
              <dd>
                {{
                  formatValue(entry.result.timings.batch_elapsed_ms, entry.result.timings.reason_codes.batch_elapsed_ms)
                }}
                <template v-if="entry.result.timings.batch_elapsed_ms !== null">ms</template>
              </dd>
            </div>
            <div>
              <dt>签名配置</dt>
              <dd>
                {{ entry.result.config.algorithm.algorithm_id }} ·
                {{ entry.result.config.algorithm.parameter_set_id }} ·
                {{ entry.result.config.algorithm.implementation_id }}
              </dd>
            </div>
            <div>
              <dt>TLS Profile</dt>
              <dd>{{ entry.result.config.tls_profile_id }}</dd>
            </div>
            <div>
              <dt>环境 / 构建</dt>
              <dd>
                {{ entry.result.environment_digest.slice(0, 12) }} ·
                {{ entry.result.build_ids.length ? entry.result.build_ids.join(', ') : '构建标识未采集' }}
              </dd>
            </div>
          </dl>
        </article>
      </div>
      <div class="comparison-checks">
        <span>可比条件</span>
        <NTag
          v-for="check in comparison.pair.checks"
          :key="check.label"
          size="tiny"
          :type="check.matches ? 'success' : 'warning'"
        >
          {{ check.label }} {{ check.matches ? '一致' : '有差异' }}
        </NTag>
      </div>
      <div v-if="comparison.pair.changedDimensions.length" class="variable-note">
        变化维度：{{ comparison.pair.changedDimensions.join(' + ') }}
        <span v-if="comparison.pair.combinedChange">（组合变化）</span>
      </div>
      <div v-else class="variable-note">两轮付款签名配置与 TLS Profile 相同。</div>
    </template>

    <div v-else class="comparison-empty">
      <NEmpty description="需要两轮完整 RunResult 才能进行对照" size="small" />
      <div v-if="comparison.entries[0]" class="single-run-hint">
        当前可见：{{ comparison.entries[0].result.run_id }} ·
        {{ comparison.entries[0].displayMode === 'history' ? '历史查看' : '实时视图' }}
      </div>
    </div>
  </NCard>
</template>

<style scoped>
.comparison-card {
  min-width: 0;
}
.section-heading,
.run-column-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.section-heading > div {
  min-width: 0;
}
h2,
p {
  margin: 0;
}
h2 {
  font-size: 14px;
  font-weight: 650;
}
.section-heading p,
.run-mode,
.comparison-checks > span,
.variable-note,
.single-run-hint {
  color: var(--text-color-3);
  font-size: 10px;
}
.section-heading p {
  margin-top: 2px;
}
.comparison-warning,
.combined-note {
  margin-top: 8px;
  font-size: 10px;
}
.run-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 10px;
}
.run-column {
  min-width: 0;
  padding: 9px;
  border: 1px solid var(--divider-color);
  border-radius: 7px;
}
.run-column-heading > div {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
}
.run-column-heading strong {
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
dl {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 8px 0 0;
}
dl > div {
  display: grid;
  grid-template-columns: 74px minmax(0, 1fr);
  gap: 6px;
}
dt,
dd {
  margin: 0;
  font-size: 10px;
}
dt {
  color: var(--text-color-3);
}
dd {
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
.comparison-checks {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  margin-top: 9px;
}
.variable-note {
  margin-top: 6px;
}
.comparison-empty {
  display: flex;
  min-height: 144px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
}
.single-run-hint {
  max-width: 100%;
  overflow-wrap: anywhere;
}
@media (max-width: 520px) {
  .run-pair {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
