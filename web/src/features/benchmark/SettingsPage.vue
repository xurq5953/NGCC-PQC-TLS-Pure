<script setup lang="ts">
import { computed, ref } from 'vue';
import { useResizeObserver } from '@vueuse/core';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmPicker from './AlgorithmPicker.vue';
import type { TransferWorkload } from '@/service/pqc/benchmark-api';
import DatasetDrawer from './DatasetDrawer.vue';
import ExperimentSummary from './ExperimentSummary.vue';
import NetworkProfileSelector from './NetworkProfileSelector.vue';
import TlsWorkspaceShell from './TlsWorkspaceShell.vue';
import TlsIcon from './TlsIcon.vue';
const store = usePqcExperimentStore();
const emit = defineEmits<{ submitted: [id: string] }>();
const container = ref<HTMLElement | null>(null);
const width = ref(1200);
const preset = ref('default');
const datasetDrawer = ref(false);
const workloadNames: Record<string, string> = {
  'single-request': '单次批量传输',
  'single-connection': '单连接连续传输',
  'connection-pool': '连接池并发传输'
};
const workloadPresets = computed(() => store.options?.workload_presets ?? []);
const selectedWorkload = computed(() => {
  const active = store.transfer;
  if (!active) return 'protocol';
  return (
    workloadPresets.value.find(({ workload }) =>
      Object.entries(workload).every(([key, value]) => active[key as keyof TransferWorkload] === value)
    )?.preset_id ?? 'custom'
  );
});
function selectWorkload(event: Event): void {
  const id = (event.target as HTMLSelectElement).value;
  if (id === 'custom') {
    store.setTransfer(
      store.transfer ?? {
        item_bytes: 256,
        request_count: 5,
        items_per_request: 1,
        connection_policy: 'single_keepalive',
        pool_size: 1
      }
    );
  } else {
    store.setTransfer(workloadPresets.value.find(row => row.preset_id === id)?.workload ?? null);
  }
}
function setPolicy(event: Event): void {
  if (!store.transfer) return;
  const connection_policy = (event.target as HTMLSelectElement).value as TransferWorkload['connection_policy'];
  store.setTransfer({
    ...store.transfer,
    connection_policy,
    pool_size: connection_policy === 'fixed_keepalive_pool' ? Math.min(store.transfer.request_count, 8) : 1,
    request_count: connection_policy === 'fresh' ? 1 : store.transfer.request_count
  });
}
useResizeObserver(container, entries => {
  width.value = entries[0]?.contentRect.width ?? 1200;
});
const frozen = computed(() => store.starting || store.optionsLoading);
const backends = computed(() => store.options?.tls_backends ?? []);
const backend = computed(() => backends.value.find(item => item.id === store.tlsBackendId));
const verifiedPresets = computed(() =>
  backend.value?.verified_pairs?.map((pair, index) => {
    const kem = backend.value?.key_establishments?.find(item => item.id === pair.key_establishment_id);
    const auth = backend.value?.tls_authentications?.find(item => item.id === pair.tls_authentication_id);
    return {
      id: String(index),
      label: `${kem?.label ?? pair.key_establishment_id} + ${auth?.label ?? pair.tls_authentication_id}`,
      pair
    };
  })
);
const presetChoices = computed(() => [
  { id: 'default', label: '自定义选择', disabled: true },
  { id: 'hybrid', label: '默认混合配置', disabled: false },
  { id: 'compare', label: '纯 PQC · 8 组对比', disabled: false },
  ...(verifiedPresets.value ?? []).map(({ id, label }) => ({ id, label, disabled: false }))
]);
function selectBackend(event: Event): void {
  store.selectBackend((event.target as HTMLSelectElement).value);
  preset.value = 'default';
}
function locate(dimension: string): void {
  if (dimension === 'dataset') {
    container.value?.querySelector('#workload-mode')?.scrollIntoView({ block: 'center' });
    return;
  }
  const target = container.value?.querySelector<HTMLElement>(
    `#${dimension === 'limit' ? 'signature' : dimension}-title`
  );
  target?.scrollIntoView({ block: 'center' });
  target?.focus({ preventScroll: true });
}
function applyPreset(): void {
  const selected = verifiedPresets.value?.find(item => item.id === preset.value);
  if (selected) {
    store.tlsMode = 'pure_pqc';
    store.selectedKeyEstablishmentIds = [selected.pair.key_establishment_id];
    store.selectedAuthenticationIds = [selected.pair.tls_authentication_id];
    store.selectedNetworkIds = ['local'];
    return;
  }
  store.tlsMode = preset.value === 'compare' ? 'pure_pqc' : 'hybrid';
  store.securityLevel = 0;
  store.classicalGroup = 'x25519';
  store.repetitions = 5;
  const signatures = store.options?.signatures.filter(item => item.available && item.family === 'ML-DSA') ?? [];
  const kems = store.options?.key_establishments.filter(item => item.available && item.family === 'ML-KEM') ?? [];
  store.selectedAuthenticationIds = (
    preset.value === 'compare' ? signatures.slice(0, 2) : signatures.filter(item => item.parameter_set === '65')
  ).map(item => item.id);
  store.selectedKeyEstablishmentIds = (
    preset.value === 'compare' ? kems.slice(0, 2) : kems.filter(item => item.parameter_set === '768')
  ).map(item => item.id);
  store.selectedNetworkIds = (
    store.options?.network_profiles.filter(
      item => item.available && (item.id === 'local' || (preset.value === 'compare' && item.id === 'delay20'))
    ) ?? []
  ).map(item => item.id);
}
</script>

<template>
  <TlsWorkspaceShell :compact="width <= 1000">
    <main ref="container" class="page benchmark-settings-v2" data-testid="pqc-experiment-settings">
      <div class="page-heading">
        <div>
          <div class="eyebrow">TLS EXPERIMENT</div>
          <h1>TLS 实验配置</h1>
          <p>选择算法与网络条件，组合规模随选择实时更新。</p>
        </div>
        <div class="header-actions">
          <label class="demo-select">
            配置方案
            <select
              v-model="preset"
              :disabled="frozen || !store.options"
              aria-label="切换配置方案"
              @change="applyPreset"
            >
              <option v-for="item in presetChoices" :key="item.id" :value="item.id" :disabled="item.disabled">
                {{ item.label }}
              </option>
            </select>
          </label>
          <button class="btn" type="button" :disabled="frozen" @click="store.initializeSettings(true)">
            <TlsIcon name="refresh" class="icon-sm" :class="{ spinning: store.optionsLoading }" />
            <span class="refresh-word">{{ store.optionsLoading ? '刷新中' : '刷新' }}</span>
            目录
          </button>
        </div>
      </div>
      <div v-if="store.optionsError" role="alert" class="dialog-callout error settings-error tls-catalog-alert">
        <strong>算法目录读取失败</strong>
        {{ store.options ? '刷新失败，当前为上次目录。' : '目录尚未加载。' }} {{ store.optionsError }}
        <button class="btn btn-small" :disabled="frozen" @click="store.initializeSettings(true)">重新读取</button>
      </div>
      <div class="layout">
        <div class="config">
          <section class="panel protocol-panel" aria-labelledby="protocol-title">
            <div class="section-head">
              <h2 id="protocol-title" class="section-title" tabindex="-1">
                <TlsIcon name="sliders" />
                连接策略
              </h2>
              <span class="section-extra reference-label">TLS 1.3</span>
            </div>
            <div class="protocol-body">
              <div class="mode-options" role="radiogroup" aria-label="TLS 密钥建立模式">
                <label class="mode-card" :class="{ selected: store.tlsMode === 'pure_pqc' }">
                  <input v-model="store.tlsMode" type="radio" name="tls-mode" value="pure_pqc" :disabled="frozen" />
                  <span>
                    <span class="mode-name">纯 PQC 密钥建立</span>
                    <span class="mode-subtitle">仅使用 PQC KEM</span>
                  </span>
                </label>
                <label class="mode-card" :class="{ selected: store.tlsMode === 'hybrid' }">
                  <input v-model="store.tlsMode" type="radio" name="tls-mode" value="hybrid" :disabled="frozen" />
                  <span>
                    <span class="mode-name">混合密钥建立</span>
                    <span class="mode-subtitle">经典 + PQC 密钥建立</span>
                  </span>
                </label>
              </div>
              <div class="protocol-fields" :class="{ pure: store.tlsMode === 'pure_pqc' }">
                <div class="field">
                  <span id="backend-label" class="field-label">TLS 库</span>
                  <select
                    v-if="backends.length > 1"
                    :value="store.tlsBackendId"
                    aria-labelledby="backend-label"
                    :disabled="frozen"
                    @change="selectBackend"
                  >
                    <option v-for="item in backends" :key="item.id" :value="item.id">
                      {{ item.label }} {{ item.backend_version
                      }}{{ !item.available && item.reason ? ' · ' + item.reason : '' }}
                    </option>
                  </select>
                  <div v-else class="field-readonly" aria-labelledby="backend-label">
                    <span>
                      {{ backend?.label ?? (store.optionsLoading ? '读取中…' : '所选库未提供') }}
                      {{ backend?.backend_version }}
                    </span>
                    <TlsIcon name="lock" />
                  </div>
                </div>
                <div v-if="store.tlsMode === 'hybrid'" class="field">
                  <label for="classical-group">经典密钥交换</label>
                  <select id="classical-group" v-model="store.classicalGroup" :disabled="frozen">
                    <option value="x25519">X25519</option>
                    <option value="p256">ECDH P-256</option>
                    <option value="p384">ECDH P-384</option>
                  </select>
                </div>
              </div>
              <div
                v-if="backend?.liboqs_version && backend.oqs_provider_version"
                class="parameter-meta implementation-meta"
              >
                <span>liboqs {{ backend.liboqs_version }}</span>
                <span>oqs-provider {{ backend.oqs_provider_version }}</span>
              </div>
            </div>
            <div class="protocol-foot">
              <TlsIcon name="info" />
              <p>
                {{
                  store.tlsMode === 'hybrid'
                    ? '混合模式仅支持目录中的兼容组合；签名算法独立选择。'
                    : '密钥建立与认证均采用 PQC；经典密钥交换不计入本组配置。'
                }}
              </p>
            </div>
          </section>
          <AlgorithmPicker />
          <section class="panel method-panel" aria-labelledby="method-title">
            <div class="section-head">
              <h2 id="method-title" class="section-title">
                <TlsIcon name="list" />
                测试方法
              </h2>
            </div>
            <fieldset class="method-editor" :disabled="frozen" aria-labelledby="method-title">
              <div class="method-fields">
                <div class="field">
                  <label for="workload-mode">负载配置</label>
                  <select id="workload-mode" :value="selectedWorkload" @change="selectWorkload">
                    <option value="protocol">协议与阶段计时</option>
                    <option v-for="row in workloadPresets" :key="row.preset_id" :value="row.preset_id">
                      {{ workloadNames[row.preset_id] ?? row.preset_id }}
                    </option>
                    <option value="custom">自定义传输</option>
                  </select>
                </div>
                <div v-if="!store.transfer" class="field">
                  <span id="method-dataset-label" class="field-label">测试数据</span>
                  <button
                    type="button"
                    class="btn method-dataset"
                    aria-haspopup="dialog"
                    aria-labelledby="method-dataset-label method-dataset-value"
                    :title="store.datasetDescription"
                    @click="datasetDrawer = true"
                  >
                    <span id="method-dataset-value">{{ store.datasetDescription }}</span>
                    <TlsIcon name="chevron" class="icon-sm" />
                  </button>
                </div>
                <div class="field">
                  <label for="cycle-repetitions">每组合采样次数</label>
                  <input
                    id="cycle-repetitions"
                    v-model.number="store.repetitions"
                    type="number"
                    min="1"
                    max="100"
                    step="1"
                  />
                </div>
              </div>
              <template v-if="store.transfer">
                <div class="method-fields">
                  <div class="field">
                    <label for="transfer-policy">连接方式</label>
                    <select id="transfer-policy" :value="store.transfer.connection_policy" @change="setPolicy">
                      <option value="fresh">每周期新建连接</option>
                      <option value="single_keepalive">单条长连接</option>
                      <option value="fixed_keepalive_pool">固定连接池</option>
                    </select>
                  </div>
                  <div class="field">
                    <label for="transfer-size">每条消息字节数</label>
                    <input
                      id="transfer-size"
                      v-model.number="store.transfer.item_bytes"
                      type="number"
                      min="1"
                      max="3072"
                      @input="store.selectDataset(null)"
                    />
                  </div>
                  <div class="field">
                    <label for="transfer-requests">每周期请求数</label>
                    <input
                      id="transfer-requests"
                      v-model.number="store.transfer.request_count"
                      type="number"
                      min="1"
                      max="2000"
                      :disabled="store.transfer.connection_policy === 'fresh'"
                      @input="store.selectDataset(null)"
                    />
                  </div>
                  <div class="field">
                    <label for="transfer-batch">每请求消息数</label>
                    <input
                      id="transfer-batch"
                      v-model.number="store.transfer.items_per_request"
                      type="number"
                      min="1"
                      max="100"
                      @input="store.selectDataset(null)"
                    />
                  </div>
                  <div v-if="store.transfer.connection_policy === 'fixed_keepalive_pool'" class="field">
                    <label for="transfer-pool">连接池规模</label>
                    <input
                      id="transfer-pool"
                      v-model.number="store.transfer.pool_size"
                      type="number"
                      min="1"
                      max="8"
                      @input="store.selectDataset(null)"
                    />
                  </div>
                </div>
                <div class="method-details">
                  <p v-if="store.workload">
                    每周期 {{ store.workload.item_count }} 条 ·
                    {{ store.workload.item_count * store.workload.item_bytes }} B 原始载荷 ·
                    {{ store.workload.request_count }} 次请求 · {{ store.workload.pool_size }} 条连接
                  </p>
                  <p>{{ store.datasetDescription }}</p>
                  <button
                    v-if="store.datasetSource === 'existing'"
                    class="btn btn-small"
                    type="button"
                    @click="store.selectDataset(null)"
                  >
                    重新生成测试数据
                  </button>
                </div>
              </template>
            </fieldset>
            <DatasetDrawer v-model:show="datasetDrawer" />
            <div class="protocol-foot">
              <TlsIcon name="info" />
              <p>同一实验组使用同一份测试数据。每个传输周期重新建立选定数量的连接。</p>
            </div>
          </section>
          <NetworkProfileSelector />
        </div>
        <aside class="summary-column" aria-label="实验概览">
          <ExperimentSummary :compact="width <= 1000" @submitted="id => emit('submitted', id)" @locate="locate" />
          <div class="summary-secondary-note">
            <strong>同一数据，逐项比较</strong>
            本组固定 TLS 模式和测试数据；分别遍历所选签名、KEM 与网络条件。
          </div>
        </aside>
      </div>
      <label class="demo-select mobile-demo" style="margin-top: 20px; justify-content: space-between">
        配置方案
        <select
          v-model="preset"
          :disabled="frozen || !store.options"
          aria-label="移动端切换配置方案"
          @change="applyPreset"
        >
          <option v-for="item in presetChoices" :key="item.id" :value="item.id" :disabled="item.disabled">
            {{ item.label }}
          </option>
        </select>
      </label>
      <div class="footer-note">
        <span>NGCC-PQC-TLS</span>
        <span>TLS SETTINGS</span>
      </div>
    </main>
  </TlsWorkspaceShell>
</template>
