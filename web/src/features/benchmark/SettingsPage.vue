<script setup lang="ts">
import { ref } from 'vue';
import { useResizeObserver } from '@vueuse/core';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmPicker from './AlgorithmPicker.vue';

import ExperimentSummary from './ExperimentSummary.vue';
const store = usePqcExperimentStore();

const emit = defineEmits<{ submitted: [id: string]; back: [] }>();

const container = ref<HTMLElement | null>(null);
const compact = ref(false);
useResizeObserver(container, entries => {
  compact.value = (entries[0]?.contentRect.width ?? 1000) < 1000;
});
</script>

<template>
  <main ref="container" class="benchmark-settings" data-testid="pqc-experiment-settings">
    <header class="lab-page-heading">
      <div>
        <h2>配置一组可比较的实验</h2>
        <p class="mt-2 text-gray-500">选择 TLS 签名算法、KEM 与网络环境，自动展开全部组合。</p>
      </div>
      <NButton :loading="store.optionsLoading" :disabled="store.starting" @click="store.initializeSettings(true)">
        刷新算法列表
      </NButton>
    </header>
    <div class="settings-grid">
      <div class="min-w-0 space-y-6">
        <section class="lab-panel protocol-settings" aria-label="TLS 协议设置">
          <header class="lab-section-heading">
            <span class="lab-number">01</span>
            <div>
              <h3>TLS 协议</h3>
              <p>TLS 1.3 · Reference C 实现</p>
            </div>
          </header>
          <div class="protocol-modes" role="group" aria-label="TLS 协议模式">
            <button
              type="button"
              :aria-pressed="store.tlsMode === 'pure_pqc'"
              :disabled="store.starting"
              @click="store.tlsMode = 'pure_pqc'"
            >
              <strong>纯 PQC TLS</strong>
              <span>PQC 密钥建立与身份认证</span>
            </button>
            <button
              type="button"
              :aria-pressed="store.tlsMode === 'hybrid'"
              :disabled="store.starting"
              @click="store.tlsMode = 'hybrid'"
            >
              <strong>混合 TLS</strong>
              <span>经典 + PQC 混合密钥建立</span>
            </button>
          </div>
          <div class="protocol-fields">
            <label>
              TLS 库
              <select v-model="store.tlsBackendId" :disabled="store.starting">
                <option
                  v-for="item in store.options?.tls_backends ?? [
                    { id: 'oqs-reference', label: 'OpenSSL + OQS', available: true }
                  ]"
                  :key="item.id"
                  :value="item.id"
                  :disabled="!item.available"
                >
                  {{ item.label }}
                </option>
              </select>
            </label>
            <label>
              最低 PQC 安全类别
              <select v-model.number="store.securityLevel" :disabled="store.starting">
                <option :value="0">全部安全强度</option>
                <option v-for="level in [1, 2, 3, 4, 5]" :key="level" :value="level">
                  NIST 类别 {{ level }} 及以上
                </option>
              </select>
            </label>
            <label v-if="store.tlsMode === 'hybrid'">
              经典密钥交换
              <select v-model="store.classicalGroup" :disabled="store.starting">
                <option value="x25519">X25519</option>
                <option value="p256">ECDH P-256</option>
                <option value="p384">ECDH P-384</option>
              </select>
            </label>
          </div>
          <p class="lab-muted mt-3 text-xs">
            {{
              store.tlsMode === 'hybrid'
                ? '按 RFC 10024 选择标准混合组；签名算法在下方独立选择。'
                : '证书链和握手认证均使用 PQC 签名。'
            }}
          </p>
          <p v-if="store.securityLevel" class="lab-muted mt-2 text-xs">
            NGCC 按官方声明强度保守映射筛选，映射不代表 NIST 认证。
          </p>
        </section>
        <NSpin :show="store.optionsLoading"><AlgorithmPicker /></NSpin>
        <section class="lab-panel">
          <header class="lab-section-heading">
            <span class="lab-number">04</span>
            <div>
              <h3>网络环境</h3>
              <p>在相同网络条件下比较算法，或固定算法观察网络影响。</p>
            </div>
          </header>
          <div>
            <div class="lab-choice-grid">
              <div
                v-for="item in store.options?.network_profiles ?? []"
                :key="item.id"
                class="lab-choice"
                :class="{ selected: store.selectedNetworkIds.includes(item.id) }"
              >
                <NCheckbox
                  :checked="store.selectedNetworkIds.includes(item.id)"
                  :disabled="store.starting || (!item.available && !store.selectedNetworkIds.includes(item.id))"
                  @update:checked="
                    checked => {
                      store.selectedNetworkIds = store.selectedNetworkIds.filter(id => id !== item.id);
                      if (checked) store.selectedNetworkIds.push(item.id);
                    }
                  "
                >
                  {{ item.label }}
                </NCheckbox>
                <p class="mt-1 text-xs text-gray-500">
                  {{
                    item.id === 'local'
                      ? '每方向附加0 ms · 不限速 · 丢包0%'
                      : item.id === 'delay20'
                        ? '每方向附加20 ms · 不限速 · 丢包0%'
                        : '每方向50 ms · 10 Mbit/s · 随机丢包1%'
                  }}
                </p>
                <p v-if="!item.available" class="text-xs text-gray-500">{{ item.reason }}</p>
              </div>
            </div>
            <NTag
              v-for="id in store.selectedNetworkIds.filter(
                id => !store.options?.network_profiles.some(item => item.id === id)
              )"
              :key="id"
              :closable="!store.starting"
              @close="store.selectedNetworkIds = store.selectedNetworkIds.filter(value => value !== id)"
            >
              {{ id }} · 已失效
            </NTag>
          </div>
        </section>
        <NButton :disabled="store.starting" @click="emit('back')">编辑业务设置</NButton>
      </div>
      <aside class="min-w-0 lab-sticky">
        <ExperimentSummary :compact="compact" @submitted="id => emit('submitted', id)" />
      </aside>
    </div>
  </main>
</template>

<style scoped>
.benchmark-settings {
  container-type: inline-size;
  font-size: 14px;
  min-width: 0;
}
.settings-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 24px;
  align-items: start;
}
.protocol-modes {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.protocol-modes button {
  text-align: left;
  padding: 14px;
  border: 1px solid var(--lab-border);
  border-radius: 8px;
}
.protocol-modes button[aria-pressed='true'] {
  border-color: var(--lab-primary);
  background: color-mix(in srgb, var(--lab-primary) 5%, var(--lab-surface));
}
.protocol-modes strong,
.protocol-modes span {
  display: block;
}
.protocol-modes span {
  font-size: 12px;
  color: var(--lab-muted);
  margin-top: 5px;
}
.protocol-fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 14px;
  margin-top: 18px;
}
.protocol-fields label {
  display: grid;
  gap: 7px;
  font-size: 13px;
}
.protocol-fields select {
  width: 100%;
  background: var(--lab-surface);
  color: inherit;
  padding: 9px;
  border: 1px solid var(--lab-border);
  border-radius: 6px;
}
@container (max-width: 999px) {
  .settings-grid {
    grid-template-columns: minmax(0, 1fr);
    padding-bottom: 80px;
  }
}
</style>
