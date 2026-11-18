<script setup lang="ts">
import type { Case } from '@/service/pqc/benchmark-api';
import MetricChart from './MetricChart.vue';
defineProps<{ rows: Case[] }>();
</script>

<template>
  <section data-testid="fixed-cycle-results">
    <p class="mb-4 lab-muted">每条观测对应一个传输周期。确认率按已收到确认的消息计算。</p>
    <MetricChart
      v-if="rows.some(row => (row.summary.metrics.online_elapsed_ms?.count ?? 0) > 1)"
      :rows="rows"
      metric="online_elapsed_ms"
      title="完整传输周期耗时 P50 / P95 (ms)"
    />
    <div class="overflow-x-auto">
      <NTable size="small">
        <thead>
          <tr>
            <th>连接方式 / TLS 组合</th>
            <th>每周期负载</th>
            <th>传输确认</th>
            <th>HTTP 完成</th>
            <th>完整传输周期耗时 (ms)</th>
            <th>完整 / 部分 / 未执行周期</th>
            <th>传输吞吐</th>
            <th>有效请求 / 秒</th>
            <th>确认消息原始载荷</th>
            <th>HTTP 请求 / 响应正文</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.case_id">
            <td>
              {{ row.summary.workload_profile?.pool_size }} 条连接 · {{ row.summary.workload_profile?.item_bytes }} B/条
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
            <td>
              {{ row.summary.http_request_body_bytes?.toLocaleString() ?? '—' }} /
              {{ row.summary.http_response_body_bytes?.toLocaleString() ?? '—' }} B
            </td>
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
