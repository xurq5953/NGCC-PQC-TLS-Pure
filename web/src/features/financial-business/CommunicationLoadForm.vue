<script setup lang="ts">
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import BusinessIcon from './BusinessIcon.vue';
import { fixedWorkloads } from './payload';
import type { Scene } from './payload';
defineProps<{ disabled: boolean; scene: Scene }>();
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
          <span class="sub">场景固定规格</span>
        </h2>
      </div>
      <span class="tiny muted">只读</span>
    </header>
    <fieldset class="panel-body business-fields" :disabled="disabled">
      <p class="hint mono">{{ fixedWorkloads[scene].id }} · financial-fixed-1</p>
      <div class="exec-chips">
        <span class="exec-chip">
          每周期请求
          <b>{{ fixedWorkloads[scene].request_count.toLocaleString() }} 次 POST</b>
        </span>
        <span class="exec-chip">
          连接方式
          <b>{{ fixedWorkloads[scene].connection }}</b>
        </span>
        <span class="exec-chip">
          执行方式
          <b>{{ scene === 'risk' ? '固定 8 并发 · 持续发送直至完成' : '顺序提交并等待确认' }}</b>
        </span>
      </div>
      <div class="execution-note">
        <BusinessIcon name="info" />
        <span>
          每周期 {{ fixedWorkloads[scene].item_count.toLocaleString() }} 个独立业务项，每请求
          {{ fixedWorkloads[scene].items_per_request }} 项。 重复采样在 TLS
          测试方法中设置；每周期独立建连，失败不自动重发。会话恢复与 0-RTT 关闭。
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
