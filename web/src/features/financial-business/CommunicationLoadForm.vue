<script setup lang="ts">
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import BusinessIcon from './BusinessIcon.vue';
defineProps<{ disabled: boolean }>();
const store = usePqcExperimentStore();
const networks = [
  { id: 'local', name: '本地基线', delay: 0, note: '不限速 · 0% 丢包' },
  { id: 'delay20', name: '时延链路', delay: 20, note: '不限速 · 0% 丢包' },
  { id: 'limited', name: '受限链路', delay: 50, note: '10 Mbit/s · 每方向 1% 丢包' }
];
function toggle(id: string): void {
  if (store.selectedNetworkIds.includes(id)) {
    if (store.selectedNetworkIds.length > 1) store.selectedNetworkIds = store.selectedNetworkIds.filter(v => v !== id);
  } else store.selectedNetworkIds = [...store.selectedNetworkIds, id];
}
</script>

<template>
  <section class="panel">
    <header class="panel-heading">
      <div class="panel-title">
        <span class="num">02</span>
        <h2>
          通信负载
          <span class="sub">沿用现有连接方式</span>
        </h2>
      </div>
      <span class="tiny muted">独立于业务场景</span>
    </header>
    <fieldset class="panel-body business-fields" :disabled="disabled">
      <div class="execution">
        <div class="field">
          <label>
            每组合目标连接轮次
            <span>不是并发数</span>
          </label>
          <div class="segmented" role="group" aria-label="连接轮次预设">
            <button
              v-for="n in [1, 5, 20, 100]"
              :key="n"
              :class="{ active: store.repetitions === n }"
              :aria-pressed="store.repetitions === n"
              @click="store.repetitions = n"
            >
              {{ n }}
            </button>
          </div>
        </div>
        <div class="field">
          <label for="rounds">自定义轮次</label>
          <div class="round-input">
            <input
              id="rounds"
              v-model.number="store.repetitions"
              type="number"
              min="1"
              max="100"
              step="1"
              :aria-invalid="!Number.isInteger(store.repetitions) || store.repetitions < 1 || store.repetitions > 100"
            />
            <span>轮</span>
          </div>
        </div>
      </div>
      <div class="exec-chips">
        <span class="exec-chip">
          每次请求
          <b>100 条报文</b>
        </span>
        <span class="exec-chip">
          连接方式
          <b>逐轮新建</b>
        </span>
        <span class="exec-chip">
          执行方式
          <b>串行</b>
        </span>
      </div>
      <div class="execution-note">
        <BusinessIcon name="info" />
        <span>
          各轮复用同一份业务样本；失败补采可能增加实际连接数。风控保留单查询语义，100
          条统一打包；不是单请求实时响应、并发接口或连接池实验。
        </span>
      </div>
      <div class="network-head">
        <strong>网络场景</strong>
        <span>支持多选 · 至少保留一个</span>
      </div>
      <div class="networks" aria-label="网络环境选择">
        <button
          v-for="n in networks"
          :key="n.id"
          class="network"
          :data-network="n.id"
          :class="{ selected: store.selectedNetworkIds.includes(n.id) }"
          :aria-pressed="store.selectedNetworkIds.includes(n.id)"
          @click="toggle(n.id)"
        >
          <div class="network-top">
            <b>{{ n.name }}</b>
            <span class="checkbox"><BusinessIcon name="check" /></span>
          </div>
          <div class="net-value">
            {{ n.delay }}
            <small>ms / 单向</small>
          </div>
          <div class="network-bottom">{{ n.note }}</div>
        </button>
      </div>
      <p class="network-foot">数值为每方向附加延迟；20 ms 对应约 40 ms 附加往返延迟。</p>
    </fieldset>
  </section>
</template>
