<script setup lang="ts">
import { computed, ref } from 'vue';
import { useResizeObserver } from '@vueuse/core';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmPicker from './AlgorithmPicker.vue';
import ExperimentSummary from './ExperimentSummary.vue';
import NetworkProfileSelector from './NetworkProfileSelector.vue';
import TlsWorkspaceShell from './TlsWorkspaceShell.vue';
import TlsIcon from './TlsIcon.vue';
const store = usePqcExperimentStore();
const emit = defineEmits<{ submitted: [id: string]; back: [] }>();
const container = ref<HTMLElement | null>(null);
const width = ref(1200);
const preset = ref('default');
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
const presetChoices = computed(() =>
  verifiedPresets.value
    ? [
        { id: 'default', label: '选择已验证组合', disabled: true },
        ...verifiedPresets.value.map(({ id, label }) => ({ id, label, disabled: false }))
      ]
    : [
        { id: 'default', label: '默认混合配置', disabled: false },
        { id: 'compare', label: '纯 PQC · 8 组对比', disabled: false }
      ]
);
function selectBackend(event: Event): void {
  store.selectBackend((event.target as HTMLSelectElement).value);
  preset.value = 'default';
}
function locate(dimension: string): void {
  if (dimension === 'dataset') {
    emit('back');
    return;
  }
  const target = container.value?.querySelector<HTMLElement>(
    `#${dimension === 'limit' ? 'signature' : dimension}-title`
  );
  target?.scrollIntoView({ block: 'center' });
  target?.focus({ preventScroll: true });
}
function applyPreset(): void {
  if (verifiedPresets.value) {
    const selected = verifiedPresets.value.find(item => item.id === preset.value);
    if (!selected) return;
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
      <div class="business-context">
        <span class="context-icon"><TlsIcon name="db" class="icon-sm" /></span>
        <span class="context-data" :title="store.datasetDescription">
          <span class="context-label">业务数据　</span>
          <strong>{{ store.datasetSource === 'auto' ? '自动生成 · 100 条' : store.datasetDescription }}</strong>
          <span v-if="store.datasetSource === 'auto'" class="context-hint">提交时生成</span>
        </span>
        <span class="context-divider"></span>
        <span>
          每组合
          <span class="context-count">{{ store.repetitions }}</span>
          次完整业务周期采样
        </span>
        <button class="text-button context-actions" type="button" :disabled="store.starting" @click="emit('back')">
          查看业务设置
          <TlsIcon name="chevron" style="width: 12px; height: 12px" />
        </button>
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
              <div class="mode-options" role="radiogroup" aria-label="TLS 协议模式">
                <label class="mode-card" :class="{ selected: store.tlsMode === 'pure_pqc' }">
                  <input
                    v-model="store.tlsMode"
                    type="radio"
                    name="tls-mode"
                    value="pure_pqc"
                    :disabled="frozen || backend?.modes?.includes('pure_pqc') === false"
                  />
                  <span>
                    <span class="mode-name">纯 PQC TLS</span>
                    <span class="mode-subtitle">PQC 密钥建立与认证</span>
                  </span>
                </label>
                <label class="mode-card" :class="{ selected: store.tlsMode === 'hybrid' }">
                  <input
                    v-model="store.tlsMode"
                    type="radio"
                    name="tls-mode"
                    value="hybrid"
                    :disabled="frozen || backend?.modes?.includes('hybrid') === false"
                  />
                  <span>
                    <span class="mode-name">混合 TLS</span>
                    <span class="mode-subtitle">经典 + PQC 密钥建立</span>
                  </span>
                </label>
              </div>
              <div class="protocol-fields" :class="{ pure: store.tlsMode === 'pure_pqc' }">
                <div class="field">
                  <span id="backend-label" class="field-label">TLS 库</span>
                  <select
                    v-if="backends.length > 1 || (!backend?.available && backends.some(item => item.available))"
                    :value="store.tlsBackendId"
                    aria-labelledby="backend-label"
                    :disabled="frozen"
                    @change="selectBackend"
                  >
                    <option v-for="item in backends" :key="item.id" :value="item.id" :disabled="!item.available">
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
                <div class="field">
                  <label for="security-level">最低 NIST 安全类别</label>
                  <select id="security-level" v-model.number="store.securityLevel" :disabled="frozen">
                    <option :value="0">全部类别</option>
                    <option v-for="level in [1, 2, 3, 4, 5]" :key="level" :value="level">
                      类别 {{ level }} 及以上
                    </option>
                  </select>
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
          <section class="panel">
            <div class="section-head"><h2 class="section-title">测试方法</h2></div>
            <div class="protocol-body field">
              <label for="cycle-repetitions">重复测量完整业务周期</label>
              <input
                id="cycle-repetitions"
                v-model.number="store.repetitions"
                type="number"
                min="1"
                max="100"
                step="1"
                :disabled="frozen"
              />
              <p>默认 5 次。同一不可变数据集独立重放，每周期重新建立场景规定的连接；不自动补采失败业务。</p>
            </div>
          </section>
          <NetworkProfileSelector />
        </div>
        <aside class="summary-column" aria-label="实验概览">
          <ExperimentSummary :compact="width <= 1000" @submitted="id => emit('submitted', id)" @locate="locate" />
          <div class="summary-secondary-note">
            <strong>同一数据，逐项比较</strong>
            本组固定 TLS 模式和业务数据；分别遍历所选签名、KEM 与网络条件。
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
