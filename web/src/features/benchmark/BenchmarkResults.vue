<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { Case } from '@/service/pqc/benchmark-api';
import { exportGroup } from '@/service/pqc/benchmark-api';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import TlsResultCharts from './TlsResultCharts.vue';
import SampleDetails from './SampleDetails.vue';
import StageAnalysis from './StageAnalysis.vue';
import FixedCycleResults from './FixedCycleResults.vue';
const props = withDefaults(defineProps<{ confirmationLabel?: string }>(), { confirmationLabel: '已确认消息' });
const store = usePqcExperimentStore();
const fixedCycle = computed(() => store.group?.config.draft.sampling_policy === 'planned_cycles');
const tab = ref(fixedCycle.value ? 'performance' : 'overall');
const axis = ref('all');
const fixed = ref<Record<string, string>>({});
const filtersExpanded = ref(false);
const filters = ref<Record<string, string[]>>({});
const outcome = ref<string | null>(null);
const exportError = ref<string | null>(null);
const exporting = ref(false);
const dimensions = computed(() => [
  { key: 'ke', label: 'KEM' },
  { key: 'auth', label: '签名算法' },
  { key: 'network', label: '网络' },
  { key: 'topology', label: '拓扑' }
]);
const axisOptions = computed(() => [
  { label: '组合配置对比', value: 'all' },
  ...dimensions.value.map(item => ({ label: `比较${item.label}`, value: item.key }))
]);
const all = computed(() => store.group?.cases ?? []);
const caseErrors = computed(() =>
  all.value.flatMap(item => (item.error ? [{ id: item.case_id, label: label(item), ...item.error }] : []))
);
const executionStages: Record<string, string> = {
  tls_binding: 'TLS 算法接入',
  network: '网络准备',
  certificate: '证书准备',
  gateway: '网关启动',
  handshake: 'TLS 握手',
  transport: '传输'
};
function certificate(item: Case): Record<string, unknown> {
  return (item.tls_profile.certificate as Record<string, unknown>) ?? {};
}
function probe(item: Case): Record<string, unknown> {
  return (item.tls_profile.probe as Record<string, unknown>) ?? {};
}
function dimension(item: Case, key: string): string {
  return key === 'ke'
    ? item.key_establishment_id
    : key === 'auth'
      ? item.tls_authentication_id
      : key === 'network'
        ? item.network_profile_id
        : item.topology;
}
function choices(key: string): { label: string; value: string }[] {
  return [...new Set(all.value.map(item => dimension(item, key)))].map(value => ({ label: value, value }));
}
watch(
  [axis, all],
  () => {
    for (const item of dimensions.value)
      if (!choices(item.key).some(value => value.value === fixed.value[item.key]))
        fixed.value[item.key] = choices(item.key)[0]?.value ?? '';
  },
  { immediate: true }
);
const visible = computed(() =>
  all.value.filter(
    item =>
      (axis.value === 'all' ||
        dimensions.value.every(dim => dim.key === axis.value || dimension(item, dim.key) === fixed.value[dim.key])) &&
      dimensions.value.every(
        dim => !filters.value[dim.key]?.length || filters.value[dim.key].includes(dimension(item, dim.key))
      ) &&
      (outcome.value === null ||
        (outcome.value === 'success' && item.summary.success > 0) ||
        (outcome.value === 'failure' &&
          (item.error || item.summary.failed + item.summary.timeout + (item.summary.partial ?? 0) > 0)) ||
        (outcome.value === 'unfinished' && item.summary.not_run + item.summary.cancelled > 0))
  )
);
function resetFilters(): void {
  filters.value = {};
  outcome.value = null;
}
watch(() => store.group?.group_id, resetFilters);
watch(fixedCycle, planned => {
  if (planned && (tab.value === 'overall' || tab.value === 'stages')) tab.value = 'performance';
});
const baselineOptions = computed(() => visible.value.map(item => ({ label: label(item), value: item.case_id })));
function label(item: Case): string {
  return `${item.signature_label ?? item.tls_authentication_id} · ${item.kem_label ?? item.key_establishment_id} · ${item.network_profile_id}`;
}
watch(visible, () => {
  if (store.baselineCaseId && !visible.value.some(item => item.case_id === store.baselineCaseId))
    store.baselineCaseId = null;
});
watch(
  () => store.baselineCaseId,
  () => {
    if (store.group) void store.openGroup(store.group.group_id, store.samplePage?.page ?? 1);
  }
);
async function exportData(kind: 'csv' | 'json'): Promise<void> {
  if (!store.group || exporting.value) return;
  exporting.value = true;
  exportError.value = null;
  try {
    const value = await exportGroup(store.group.group_id, kind);
    const url = URL.createObjectURL(new Blob([value.content], { type: value.content_type }));
    const link = document.createElement('a');
    link.href = url;
    link.download = value.filename;
    link.click();
    URL.revokeObjectURL(url);
  } catch (error) {
    exportError.value = error instanceof Error ? error.message : '导出失败';
  } finally {
    exporting.value = false;
  }
}
async function sampleCase(value: string | null): Promise<void> {
  store.sampleCaseId = value;
  if (store.group) await store.openGroup(store.group.group_id);
}
async function selectComparison(value: string): Promise<void> {
  tab.value = 'details';
  await sampleCase(value);
}
</script>

<template>
  <section v-if="store.group" class="lab-panel">
    <div class="mb-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <button
        type="button"
        class="text-button flex items-center gap-2 text-left"
        :aria-expanded="filtersExpanded"
        aria-controls="pqc-result-filters"
        @click="filtersExpanded = !filtersExpanded"
      >
        <span aria-hidden="true">{{ filtersExpanded ? '▾' : '▸' }}</span>
        筛选组合 · 当前显示 {{ visible.length }} / {{ all.length }}
      </button>
      <slot name="group-status" />
    </div>
    <div id="pqc-result-filters" :hidden="!filtersExpanded">
      <div class="mb-4 flex flex-wrap gap-3" data-testid="pqc-result-filters">
        <NSelect
          v-for="item in dimensions"
          :key="item.key"
          v-model:value="filters[item.key]"
          multiple
          clearable
          filterable
          :options="choices(item.key)"
          :placeholder="`筛选${item.label}`"
          :aria-label="`筛选${item.label}`"
          class="min-w-44 flex-1"
        />
        <NSelect
          v-model:value="outcome"
          clearable
          placeholder="轮次状态"
          aria-label="轮次状态"
          :options="[
            { value: 'success', label: '有成功轮次' },
            { value: 'failure', label: '有失败或超时' },
            { value: 'unfinished', label: '有取消或未执行' }
          ]"
          class="min-w-44 flex-1"
        />
        <NButton @click="resetFilters">清除筛选</NButton>
      </div>
    </div>
    <div class="mb-4 flex flex-wrap gap-3">
      <NSelect v-model:value="axis" :options="axisOptions" class="w-52" />
      <template v-for="item in dimensions" :key="item.key">
        <NSelect
          v-if="axis !== 'all' && axis !== item.key"
          v-model:value="fixed[item.key]"
          :options="choices(item.key)"
          :placeholder="`固定${item.label}`"
          class="min-w-44 w-60"
        />
      </template>
      <NSelect
        v-model:value="store.baselineCaseId"
        :options="baselineOptions"
        clearable
        placeholder="选择当前可比组合为基线"
        class="min-w-52 flex-1"
      />
      <NButton :loading="exporting" @click="exportData('csv')">导出CSV</NButton>
      <NButton :loading="exporting" @click="exportData('json')">导出组JSON</NButton>
    </div>
    <NAlert v-if="exportError" type="error" class="mb-3">{{ exportError }}</NAlert>
    <NTabs v-model:value="tab" type="line" animated>
      <NTabPane v-if="!fixedCycle" name="overall" tab="图表比较" display-directive="show:lazy">
        <TlsResultCharts :group-id="store.group.group_id" :rows="visible" @details="selectComparison" />
      </NTabPane>
      <NTabPane name="performance" tab="耗时与吞吐" display-directive="show:lazy">
        <FixedCycleResults :rows="visible" :planned-cycles="fixedCycle" />
      </NTabPane>
      <NTabPane v-if="!fixedCycle" name="stages" tab="阶段分析" display-directive="show:lazy">
        <StageAnalysis :key="store.group.group_id" :rows="visible" :tls="true" />
      </NTabPane>
      <NTabPane name="details" tab="详细数据" display-directive="show:lazy">
        <details v-if="caseErrors.length" class="mb-4" open>
          <summary>{{ caseErrors.length }} 个组合出现运行错误</summary>
          <ul class="mt-2 space-y-2">
            <li v-for="item in caseErrors" :key="item.id">
              {{ item.label }} · {{ executionStages[item.stage] ?? item.stage }} · {{ item.message }}
            </li>
          </ul>
        </details>
        <NAlert v-if="store.group.config.environment?.tls_preparation_failures?.length" type="warning" class="mb-4">
          <p>TLS 准备期间的失败尝试（不计入性能统计）：</p>
          <p v-for="(attempt, index) in store.group.config.environment.tls_preparation_failures" :key="index">
            {{ attempt.tls_authentication_id }} / {{ attempt.key_establishment_id }} · 尝试
            {{ attempt.attempt_index }} · {{ attempt.error.message }}
          </p>
        </NAlert>
        <details class="mb-4">
          <summary class="cursor-pointer lab-muted mb-3">TLS 证书与协议证据</summary>
          <div class="mb-4 overflow-x-auto">
            <NTable size="small">
              <thead>
                <tr>
                  <th>TLS 签名 / KEM / 网络</th>
                  <th>叶子公钥 / CA / 签发签名</th>
                  <th>证书DER大小（叶子 / 发送链）</th>
                  <th>登记CertificateVerify / 本连接观测</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in visible" :key="item.case_id">
                  <td>{{ label(item) }}</td>
                  <td>
                    {{ certificate(item).public_key_type ?? '—' }} / {{ certificate(item).ca_public_key_type ?? '—' }} /
                    {{ certificate(item).issuer_signature_algorithm ?? '—' }}
                  </td>
                  <td>
                    {{ certificate(item).leaf_der_bytes ?? '—' }} /
                    {{ certificate(item).sent_chain_der_bytes ?? '—' }} B
                  </td>
                  <td>
                    {{ probe(item).probe_certificate_verify_scheme ?? '—' }}（绑定已验证） /
                    未单独采集（not_exposed_by_transport）
                  </td>
                </tr>
              </tbody>
            </NTable>
          </div>
        </details>
        <NSelect
          :value="store.sampleCaseId"
          :options="all.map(item => ({ label: label(item), value: item.case_id }))"
          clearable
          placeholder="按Case筛选逐轮数据"
          class="mb-3"
          @update:value="sampleCase"
        />
        <p class="mb-3">
          {{ props.confirmationLabel }}：仅计入匹配实验身份与载荷摘要的完整确认。HTTP 请求体/响应体大小不是 TLS
          握手线上字节数。
        </p>
        <SampleDetails :items="store.samplePage?.items ?? []" />
        <NPagination
          v-if="store.samplePage"
          :page="store.samplePage.page"
          :page-size="20"
          :item-count="store.samplePage.total"
          @update:page="page => store.group && store.openGroup(store.group.group_id, page)"
        />
        <NCollapse class="mt-4">
          <NCollapseItem title="实际配置与计量方法" name="method">
            <p class="mb-3">
              {{
                fixedCycle
                  ? '完整传输周期从实际 TLS 建连开始，计至最终确认或终止；每个周期仅一条观测。'
                  : 'TCP、TLS 和请求总耗时使用同一 HTTP 客户端时钟。在线耗时从实验组准备完成后开始计量。'
              }}
            </p>
            <pre class="max-h-100 overflow-auto whitespace-pre-wrap break-all text-xs">{{
              JSON.stringify(store.group.config, null, 2)
            }}</pre>
          </NCollapseItem>
        </NCollapse>
      </NTabPane>
    </NTabs>
  </section>
</template>
