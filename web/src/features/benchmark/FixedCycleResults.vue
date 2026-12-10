<script setup lang="ts">
import type { Case } from '@/service/pqc/benchmark-api';
import MetricChart from './MetricChart.vue';
defineProps<{ rows: Case[]; plannedCycles: boolean }>();
function rate(value?: number | null): string {
  return value == null ? '—' : `${(value * 100).toFixed(1)}%`;
}
</script>

<template>
  <section data-testid="fixed-cycle-results">
    <p class="mb-4 lab-muted">
      {{
        plannedCycles
          ? '按计划执行独立传输周期。确认率以计划消息数为分母。'
          : '按目标成功轮数采样。失败尝试计入尝试成功率。'
      }}
    </p>
    <MetricChart
      v-if="rows.some(row => (row.summary.metrics.online_elapsed_ms?.count ?? 0) > 1)"
      :rows="rows"
      metric="online_elapsed_ms"
      :title="plannedCycles ? '完整传输周期耗时 P50 / P95 (ms)' : '在线耗时 P50 / P95 (ms)'"
    />
    <p v-if="rows.some(row => (row.summary.metrics.online_elapsed_ms?.count ?? 0) > 1)" class="mb-4 lab-muted">
      图中横轴数字对应下方表格首列编号 #，完整配置名称见编号同行的「连接方式 / TLS 组合」。
    </p>
    <div class="overflow-x-auto">
      <NTable size="small">
        <thead>
          <tr>
            <th>#</th>
            <th>连接方式 / TLS 组合</th>
            <th>{{ plannedCycles ? '每周期负载' : '每次尝试负载' }}</th>
            <th>传输确认</th>
            <th>HTTP 完成</th>
            <th>{{ plannedCycles ? '完整传输周期耗时 (ms)' : '在线耗时 (ms)' }}</th>
            <th>{{ plannedCycles ? '完整 / 部分 / 未执行周期' : '成功 / 尝试 / 未达目标' }}</th>
            <th>{{ plannedCycles ? '周期成功率' : '尝试成功率' }}</th>
            <th>相对耗时</th>
            <th>传输吞吐</th>
            <th>有效请求 / 秒</th>
            <th>确认消息原始载荷</th>
            <th>HTTP 请求 / 响应正文</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, index) in rows" :key="row.case_id">
            <td class="whitespace-nowrap font-medium">{{ index + 1 }}</td>
            <td>
              {{ row.summary.workload_profile?.pool_size }} 条连接
              <span v-if="plannedCycles">· {{ row.summary.workload_profile?.item_bytes }} B/条</span>
              <br />
              {{ row.signature_label }} · {{ row.kem_label }}
              <br />
              <small class="lab-muted">
                {{ row.key_establishment_id }} · {{ row.tls_authentication_id }} / {{ row.network_profile_id }}
              </small>
            </td>
            <td>
              {{ row.summary.workload_profile?.item_count.toLocaleString() }} 项 /
              {{ row.summary.workload_profile?.request_count.toLocaleString() }} POST
            </td>
            <td>
              {{ row.summary.confirmed_count }} / {{ row.summary.planned_count }}
              <br />
              {{ rate(row.summary.confirmation_rate) }}
            </td>
            <td>
              {{ row.summary.completed_requests ?? '未知' }} / {{ row.summary.planned_requests }}
              <small v-if="row.summary.request_counts_reason">· Worker 中断，客户端完成状态未知</small>
            </td>
            <td>
              <template v-if="row.summary.single_cycle_elapsed_ms != null">
                {{ row.summary.single_cycle_elapsed_ms.toFixed(3) }} · 一次观测
              </template>
              <template v-else>
                {{ row.summary.metrics.online_elapsed_ms?.p50 ?? '—' }} /
                {{ row.summary.metrics.online_elapsed_ms?.p95 ?? '—' }} · P50 / P95
              </template>
              <small v-if="row.summary.metrics.online_elapsed_ms?.small_sample">· 小样本</small>
            </td>
            <td>
              {{ row.summary.success }} /
              {{ plannedCycles ? (row.summary.partial ?? 0) : row.summary.started_repeats }} / {{ row.summary.not_run }}
            </td>
            <td>{{ rate(plannedCycles ? row.summary.cycle_success_rate : row.summary.attempt_success_rate) }}</td>
            <td>{{ row.relative_elapsed?.toFixed(3) ?? '—' }}</td>
            <td>{{ row.summary.confirmed_throughput?.toFixed(2) ?? '—' }} 项/s</td>
            <td>{{ row.summary.effective_request_rate?.toFixed(2) ?? '—' }}</td>
            <td>{{ row.summary.raw_payload_bytes?.toLocaleString() ?? '—' }} B</td>
            <td>
              {{ row.summary.http_request_body_bytes?.toLocaleString() ?? '—' }} /
              {{ row.summary.http_response_body_bytes?.toLocaleString() ?? '—' }} B
            </td>
          </tr>
        </tbody>
      </NTable>
    </div>
  </section>
</template>
