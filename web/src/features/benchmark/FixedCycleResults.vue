<script setup lang="ts">
import type { Case } from '@/service/pqc/benchmark-api';
import MetricChart from './MetricChart.vue';
defineProps<{ rows: Case[] }>();
</script>

<template>
  <section data-testid="fixed-cycle-results">
    <p class="mb-4 lab-muted">
      每条观测是一次完整业务周期。确认率包含部分完成，未发送、超时与取消均不计为成功；重复发送量不代表新增金融交易。
    </p>
    <MetricChart
      v-if="rows.some(row => (row.summary.metrics.online_elapsed_ms?.count ?? 0) > 1)"
      :rows="rows"
      metric="online_elapsed_ms"
      title="完整业务周期耗时 P50 / P95 (ms)"
    />
    <div class="overflow-x-auto">
      <NTable size="small">
        <thead>
          <tr>
            <th>场景 / TLS 组合</th>
            <th>每周期固定规模</th>
            <th>业务确认</th>
            <th>HTTP 完成</th>
            <th>完整业务周期耗时 (ms)</th>
            <th>完整 / 部分 / 未执行周期</th>
            <th>业务吞吐</th>
            <th>有效请求 / 秒</th>
            <th>确认业务净载荷</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.case_id">
            <td>
              {{ row.summary.workload_profile?.id }}
              <small>
                · {{ row.summary.workload_profile?.execution_version ?? 'financial-execution-1' }} ·
                {{
                  row.summary.workload_profile?.scheduling_policy === 'fixed_concurrency'
                    ? '固定 8 并发持续发送'
                    : row.summary.workload_profile?.scheduling_policy === 'legacy_fixed_rate'
                      ? '旧固定速率策略'
                      : '顺序确认'
                }}
              </small>
              <br />
              {{ row.signature_label }} · {{ row.kem_label }}
            </td>
            <td>
              {{ row.summary.workload_profile?.item_count.toLocaleString() }} 项 /
              {{ row.summary.workload_profile?.request_count.toLocaleString() }} POST
            </td>
            <td>
              {{ row.summary.confirmed_count }} / {{ row.summary.planned_count }}
              <br />
              {{ row.summary.success_rate == null ? '—' : `${(row.summary.success_rate * 100).toFixed(1)}%` }}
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
            <td>{{ row.summary.success }} / {{ row.summary.partial ?? 0 }} / {{ row.summary.not_run }}</td>
            <td>{{ row.summary.confirmed_throughput?.toFixed(2) ?? '—' }} 项/s</td>
            <td>{{ row.summary.effective_request_rate?.toFixed(2) ?? '—' }}</td>
            <td>{{ row.summary.raw_payload_bytes?.toLocaleString() ?? '—' }} B</td>
          </tr>
        </tbody>
      </NTable>
    </div>
    <p class="mt-4 lab-muted">
      TLS 公钥操作 CPU 数据仅在实际采集并验证后展示。本执行模式尚未接入逐握手 CPU 追踪，相关值缺测；旧 curl
      阶段数据不适用于持久连接周期。
    </p>
  </section>
</template>
