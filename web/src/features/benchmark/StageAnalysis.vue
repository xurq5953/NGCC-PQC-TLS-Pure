<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { Case } from '@/service/pqc/benchmark-api';
import {
  KEM_CPU,
  SIGN_CPU,
  HYBRID_CPU,
  NETWORK_STAGES,
  stageLabel,
  stageNetworkKey,
  stageNetworkLabel,
  stageValue
} from '@/service/pqc/stage-analysis';
import StageColumnChart from './StageColumnChart.vue';
const props = defineProps<{ rows: Case[]; tls: boolean }>();
const percentile = ref<'p50' | 'p95'>('p50');
const network = ref('');
const checked = ref<string[]>([]);
const notice = ref('');
const networkOptions = computed(() => [
  ...new Map(
    props.rows.map(row => [stageNetworkKey(row), { value: stageNetworkKey(row), label: stageNetworkLabel(row) }])
  ).values(),
  { value: 'all', label: '全部网络（直接归因不成立）' }
]);
const available = computed(() =>
  props.rows.filter(row => network.value === 'all' || stageNetworkKey(row) === network.value)
);
const selected = computed(() => available.value.filter(row => checked.value.includes(row.case_id)).slice(0, 6));
const mixed = computed(() => new Set(selected.value.map(stageNetworkKey)).size > 1);
function reset(): void {
  checked.value = available.value.slice(0, 4).map(row => row.case_id);
  notice.value = '';
}
function choose(ids: string[]): void {
  notice.value = ids.length > 6 ? '竖向柱状图最多比较 6 个配置，其余配置可在下方完整指标表查看。' : '';
  checked.value = ids.slice(0, 6);
}
watch(
  networkOptions,
  options => {
    if (!options.some(option => option.value === network.value)) network.value = options[0]?.value ?? '';
  },
  { immediate: true }
);
watch(network, reset, { immediate: true });
watch(available, (rows, previous) => {
  const valid = checked.value.filter(id => rows.some(row => row.case_id === id));
  if ((checked.value.length && !valid.length) || (!previous?.length && rows.length)) reset();
  else checked.value = valid;
});
const hybrid = computed(() => available.value.some(row => row.summary.tls_crypto_cpu?.kem_scope === 'hybrid_combined'));
const kemMetrics = computed(() => (hybrid.value ? HYBRID_CPU : KEM_CPU));
const metrics = computed(() => [...kemMetrics.value, ...SIGN_CPU, ...NETWORK_STAGES]);
function display(row: Case, key: string): string {
  const value = stageValue(row, key, percentile.value);
  if (value === null) {
    if (!key.endsWith('_cpu_ns')) return '—';
    return !row.summary.tls_crypto_cpu || row.summary.metrics[key]?.reason === 'historical_not_collected'
      ? '历史未采集'
      : '未采集';
  }
  return (value / (key.endsWith('_cpu_ns') ? 1000 : 1)).toLocaleString('en-US', { maximumFractionDigits: 3 });
}
</script>

<template>
  <section class="stages" aria-label="阶段分析">
    <header>
      <h3>阶段分析</h3>
      <p>
        {{
          tls
            ? '竖向分组柱状图 · 密码 CPU 运算与协议、网络阶段分别计量'
            : '旧版实验网络观测 · 独立 TLS CPU 计时未采集时留空'
        }}
      </p>
    </header>
    <div class="stage-toolbar">
      <label>
        对比网络
        <NSelect v-model:value="network" :options="networkOptions" aria-label="阶段对比网络" class="network-select" />
      </label>
      <NRadioGroup v-model:value="percentile" size="small" aria-label="阶段分析分位数" class="percentile-control">
        <NRadioButton value="p50">P50</NRadioButton>
        <NRadioButton value="p95">P95</NRadioButton>
      </NRadioGroup>
      <NSelect
        :value="checked"
        multiple
        clearable
        filterable
        :max-tag-count="1"
        aria-label="阶段比较配置"
        placeholder="比较配置（最多 6 个）"
        :options="available.map(row => ({ value: row.case_id, label: stageLabel(row, network === 'all') }))"
        class="case-select"
        @update:value="choose"
      />
      <NButton size="small" @click="reset">重置</NButton>
    </div>
    <p v-if="notice" role="status" class="note">{{ notice }}</p>
    <NAlert v-if="mixed" type="warning" class="mb-3">网络条件不同，直接归因不成立。</NAlert>
    <NEmpty v-if="!selected.length" :description="rows.length ? '选择配置开始对比' : '当前筛选条件下没有实验组合'" />
    <template v-else>
      <h3 class="section-title">密码计算 CPU 耗时</h3>
      <div class="cpu-charts">
        <StageColumnChart
          :rows="selected"
          :metrics="kemMetrics"
          :percentile="percentile"
          cpu
          :title="hybrid ? '混合密钥建立 CPU' : 'KEM 计算'"
          :subtitle="
            hybrid
              ? '组合 CPU：PQC + 经典部分；未将组合总时间标作纯 KEM'
              : '握手临时密钥 · 客户端 KeyGen / 服务端 Encaps / 客户端 Decaps'
          "
        />
        <StageColumnChart
          :rows="selected"
          :metrics="SIGN_CPU"
          :percentile="percentile"
          cpu
          title="TLS 认证签名"
          subtitle="仅 CertificateVerify · 服务端 Sign / 客户端 Verify，不含证书链验签"
        />
      </div>
      <div class="config-map">
        <div v-for="(row, index) in selected" :key="row.case_id">
          <b>{{ String(index + 1).padStart(2, '0') }}</b>
          <span>{{ stageLabel(row, network === 'all') }}</span>
        </div>
      </div>
      <h3 class="section-title">协议与网络阶段耗时</h3>
      <StageColumnChart
        :rows="selected"
        :metrics="NETWORK_STAGES"
        :percentile="percentile"
        title="TCP / TLS / TLS 后交换"
        subtitle="curl 壁钟观测 · 各指标按自身成功样本计算分位数"
      />
      <p class="measurement-note">
        密码 CPU 时间来自真实 TLS 握手内运算插桩；网络阶段来自 curl
        壁钟观测；二者不属于可以相加的统一总时长。未采集的指标不绘制为零值柱。
      </p>
    </template>
    <h3 class="section-title">阶段指标明细 · {{ percentile.toUpperCase() }}</h3>
    <p class="note">
      当前网络下全部 {{ available.length }} 个配置；CPU 单位 µs，网络单位 ms。原始纳秒与采集来源见详细数据。
    </p>
    <div class="stage-table" role="region" aria-label="阶段指标完整表" tabindex="0">
      <NTable size="small">
        <thead>
          <tr>
            <th>配置</th>
            <th v-for="metric in metrics" :key="metric.key">
              {{ metric.label.split(' · ')[0] }} ({{ metric.key.endsWith('_cpu_ns') ? 'µs' : 'ms' }})
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in available" :key="row.case_id">
            <td>{{ stageLabel(row, network === 'all') }}</td>
            <td
              v-for="metric in metrics"
              :key="metric.key"
              :title="`该指标参与统计的有效采样：${row.summary.metrics[metric.key]?.count ?? 0} 次`"
            >
              {{ display(row, metric.key) }}
            </td>
          </tr>
        </tbody>
      </NTable>
    </div>
  </section>
</template>

<style scoped>
.stages {
  min-width: 0;
  color: var(--lab-text);
}
h3,
p {
  margin: 0;
}
header {
  margin: 8px 0 16px;
}
h3 {
  font-size: 16px;
  font-weight: 600;
}
header p,
.note {
  color: var(--lab-muted);
  font-size: 12px;
  line-height: 1.7;
  margin: 5px 0 10px;
}
.stage-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--lab-border);
  border-radius: 8px;
  background: var(--lab-background);
}
.stage-toolbar label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  min-width: 0;
}
.network-select {
  width: 200px;
  max-width: 100%;
}
.percentile-control {
  display: inline-flex;
  flex-shrink: 0;
  white-space: nowrap;
}
.case-select {
  min-width: 180px;
  flex: 1;
}
.section-title {
  margin: 18px 0 12px;
}
.cpu-charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}
.config-map {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 7px;
  margin-top: 10px;
}
.config-map > div {
  display: flex;
  align-items: start;
  gap: 5px;
  font-size: 11px;
  padding: 8px;
  background: var(--lab-background);
  border-radius: 5px;
  overflow-wrap: anywhere;
}
.config-map b {
  color: var(--lab-primary);
}
.measurement-note {
  padding: 10px 12px;
  margin-top: 14px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--lab-muted);
  border-left: 3px solid var(--lab-primary);
  background: var(--lab-background);
}
.stage-table {
  max-width: 100%;
  overflow-x: auto;
}
.stage-table :deep(table) {
  min-width: 1150px;
  table-layout: fixed;
  font-size: 12px;
}
.stage-table :deep(th:first-child),
.stage-table :deep(td:first-child) {
  width: 260px;
  overflow-wrap: anywhere;
}
.stage-table :deep(td:not(:first-child)) {
  font-variant-numeric: tabular-nums;
  text-align: right;
  white-space: nowrap;
}
@media (max-width: 850px) {
  .cpu-charts {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 450px) {
  .stage-toolbar label {
    width: 100%;
  }
  .network-select {
    flex: 1;
  }
  .case-select {
    min-width: 0;
    flex-basis: calc(100% - 65px);
  }
}
</style>
