<script setup lang="ts">
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import TlsIcon from './TlsIcon.vue';
const store = usePqcExperimentStore();
function toggle(id: string): void {
  if (store.starting || store.optionsLoading) return;
  if (store.selectedNetworkIds.includes(id))
    store.selectedNetworkIds = store.selectedNetworkIds.filter(value => value !== id);
  else if (store.options?.network_profiles.find(item => item.id === id)?.available) store.selectedNetworkIds.push(id);
}
</script>

<template>
  <section class="panel network-panel" aria-labelledby="network-title">
    <div class="section-head">
      <div class="network-head-copy">
        <h2 id="network-title" class="section-title" tabindex="-1">
          <TlsIcon name="network" />
          网络条件
        </h2>
        <span class="section-extra">可多选 · 每种网络分别执行全部算法组合</span>
      </div>
    </div>
    <div class="network-cards">
      <label
        v-for="item in store.options?.network_profiles ?? []"
        :key="item.id"
        class="network-card"
        :class="{ selected: store.selectedNetworkIds.includes(item.id) }"
      >
        <span class="network-card-head">
          <span>{{ item.id === 'delay20' ? '附加延迟' : item.id === 'limited' ? '受限网络' : item.label }}</span>
          <input
            type="checkbox"
            :checked="store.selectedNetworkIds.includes(item.id)"
            :disabled="
              store.starting || store.optionsLoading || (!item.available && !store.selectedNetworkIds.includes(item.id))
            "
            :aria-label="item.label"
            @change="toggle(item.id)"
          />
        </span>
        <span class="network-card-body">
          <span class="network-value">{{ item.delay_ms_per_direction ?? '—' }}</span>
          <span class="network-unit">ms</span>
        </span>
        <span class="network-caption">
          每方向 ·
          {{
            item.rate_mbit_per_direction === null
              ? '不限速'
              : item.rate_mbit_per_direction == null
                ? '带宽参数未提供'
                : `${item.rate_mbit_per_direction} Mbit/s`
          }}
          · 丢包 {{ item.loss_percent_per_direction == null ? '参数未提供' : `${item.loss_percent_per_direction}%` }}
        </span>
        <span v-if="!item.available" class="parameter-help error">{{ item.reason || '当前不可用' }}</span>
      </label>
    </div>
    <button
      v-for="id in store.selectedNetworkIds.filter(
        id => store.options && !store.options.network_profiles.some(item => item.id === id)
      )"
      :key="id"
      type="button"
      class="chip invalid"
      :disabled="store.starting || store.optionsLoading"
      :aria-label="`移除 ${id}`"
      @click="toggle(id)"
    >
      {{ id }} · 目录项已失效 ×
    </button>
    <div class="network-foot">
      <TlsIcon name="info" />
      延迟为每方向附加值，不是端到端 RTT。
    </div>
  </section>
</template>
