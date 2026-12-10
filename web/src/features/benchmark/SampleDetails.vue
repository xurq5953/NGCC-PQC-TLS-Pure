<script setup lang="ts">
import { computed, ref, watch } from 'vue';
const props = defineProps<{ items: Record<string, unknown>[] }>();
const search = ref('');
const status = ref<string | null>(null);
const statusLabels: Record<string, string> = {
  success: '成功',
  partial: '部分完成',
  failed: '失败',
  timeout: '超时',
  cancelled: '已取消'
};
const fixedCycle = computed(() => props.items.some(item => item.sampling_policy === 'planned_cycles'));
const statuses = computed(() =>
  [...new Set(props.items.map(item => String(item.status)))].map(value => ({
    value,
    label: statusLabels[value] ?? value
  }))
);
const visible = computed(() =>
  props.items.filter(
    item =>
      (!status.value || item.status === status.value) &&
      `${item.case_id} ${item.request_id}`.toLowerCase().includes(search.value.toLowerCase())
  )
);
const pageIdentity = computed(() =>
  JSON.stringify(props.items.map(item => [item.case_id, item.repeat_index, item.request_id]))
);
watch(pageIdentity, () => {
  search.value = '';
  status.value = null;
});
function nested(item: Record<string, unknown>, key: string, field: string): unknown {
  const value = item[key];
  return value && typeof value === 'object' ? (value as Record<string, unknown>)[field] : null;
}
function display(value: unknown): string {
  return typeof value === 'number'
    ? value.toLocaleString('zh-CN', { maximumFractionDigits: 3 })
    : typeof value === 'string'
      ? value
      : '—';
}
</script>

<template>
  <section data-testid="pqc-sample-details">
    <div class="lab-toolbar">
      <NInput v-model:value="search" clearable placeholder="搜索本页 Case / 请求编号" />
      <NSelect v-model:value="status" :options="statuses" clearable placeholder="本页运行状态" />
    </div>
    <p class="lab-muted mb-3">
      本页 {{ visible.length }} / {{ items.length }} 条样本；搜索和状态筛选仅作用于当前页，翻页后重置。
    </p>
    <div class="overflow-x-auto">
      <NTable size="small">
        <thead>
          <tr>
            <th>{{ fixedCycle ? '完整传输周期' : '尝试 / 目标成功轮次' }}</th>
            <th>状态</th>
            <th>已确认</th>
            <th>{{ fixedCycle ? '完整传输周期耗时 (ms)' : '在线链路 (ms)' }}</th>
            <th>{{ fixedCycle ? '完成 / 计划 HTTP 请求' : 'TCP / TLS (ms)' }}</th>
            <th>运行证据</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, index) in visible" :key="String(item.request_id ?? index)">
            <td>
              <strong>#{{ item.repeat_index }}</strong>
              <p v-if="item.target_repeat_index" class="lab-muted text-xs">
                目标第 {{ item.target_repeat_index }} 次成功
                <span v-if="item.retry_index">· 重试 {{ item.retry_index }}</span>
              </p>
              <p class="lab-muted text-xs" :title="String(item.case_id)">{{ String(item.case_id).slice(0, 12) }}</p>
            </td>
            <td>
              <NTag size="small" :type="item.status === 'success' ? 'success' : 'warning'">
                {{ statusLabels[String(item.status)] ?? item.status }}
              </NTag>
              <p v-if="nested(item, 'error', 'error_code')" class="text-xs">
                {{ nested(item, 'error', 'error_code') }}
              </p>
              <p v-if="nested(item, 'error', 'message')" class="text-xs">{{ nested(item, 'error', 'message') }}</p>
              <p v-if="item.target_repeat_index && item.status !== 'success'" class="lab-muted text-xs">
                不计入性能统计
              </p>
            </td>
            <td>{{ display(item.confirmed_count) }}</td>
            <td>{{ display(item.online_elapsed_ms) }}</td>
            <td v-if="fixedCycle">{{ item.completed_requests }} / {{ item.planned_requests }}</td>
            <td v-else>
              {{ display(nested(item, 'curl', 'tcp_connect_observed_ms')) }} /
              {{ display(nested(item, 'curl', 'tls_phase_observed_ms')) }}
            </td>
            <td>
              <details>
                <summary class="cursor-pointer whitespace-nowrap">完整证据</summary>
                <pre class="max-h-80 max-w-96 overflow-auto whitespace-pre-wrap break-all text-xs">{{
                  JSON.stringify(item, null, 2)
                }}</pre>
              </details>
            </td>
          </tr>
        </tbody>
      </NTable>
    </div>
    <NEmpty v-if="!visible.length" description="当前页无匹配样本" class="my-4" />
  </section>
</template>
