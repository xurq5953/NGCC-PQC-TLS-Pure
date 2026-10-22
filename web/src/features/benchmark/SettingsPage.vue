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
        <span class="lab-kicker">EXPERIMENT SETTINGS</span>
        <h2>配置一组可比较的实验</h2>
        <p class="mt-2 text-gray-500">选择签名算法、密钥建立、身份认证与网络环境，自动展开全部组合。</p>
      </div>
      <NButton :loading="store.optionsLoading" :disabled="store.starting" @click="store.initializeSettings()">
        刷新能力
      </NButton>
    </header>
    <div class="settings-grid">
      <div class="min-w-0 space-y-6">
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
            <p class="mb-2 text-xs text-gray-500">
              实际拓扑：{{
                [
                  ...new Set(
                    store.options?.network_profiles
                      .filter(item => store.selectedNetworkIds.includes(item.id))
                      .map(item => item.topology)
                      .filter(Boolean)
                  )
                ].join(' / ') || '尚未确认'
              }}
            </p>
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
        <section class="lab-panel">
          <header class="lab-section-heading">
            <span class="lab-number">05</span>
            <div>
              <h3>TLS 协议</h3>
              <p>固定连接策略，保持实验条件一致。</p>
            </div>
          </header>
          <NSelect value="1.3" :options="[{ label: 'TLS 1.3', value: '1.3' }]" disabled />
          <p class="mt-2 text-gray-500">当前执行环境仅支持 TLS 1.3；每次调用建立新连接。</p>
        </section>
        <NButton :disabled="store.starting" @click="emit('back')">上一步：业务数据</NButton>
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
@container (max-width: 999px) {
  .settings-grid {
    grid-template-columns: minmax(0, 1fr);
    padding-bottom: 80px;
  }
}
</style>
