<script setup lang="ts">
import { computed, ref } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import CombinationDrawer from './CombinationDrawer.vue';
import TlsIcon from './TlsIcon.vue';
const store = usePqcExperimentStore();
defineProps<{ compact: boolean }>();
const emit = defineEmits<{ submitted: [id: string]; locate: [dimension: string] }>();
const combinations = ref(false);
const summary = ref<HTMLElement | null>(null);
const combinationTrigger = ref<HTMLElement | null>(null);
const calls = computed(() => store.caseCount * store.repetitions);
const disabled = computed(() => !!store.submitReason || store.starting || store.creating);
const canSelectLocal = computed(
  () =>
    store.workload &&
    store.selectedNetworkIds.some(id => id !== 'local') &&
    store.networkChoices.some(item => item.id === 'local' && item.available)
);
const dimensionLabels: Record<string, string> = {
  signature: '定位签名',
  kem: '定位 KEM',
  network: '定位网络',
  protocol: '定位连接策略',
  dataset: '编辑测试方法',
  limit: '调整选择'
};
async function start(verifyOnly = false): Promise<void> {
  const id = await store.start(verifyOnly);
  if (id) emit('submitted', id);
}
function showSummary(): void {
  summary.value?.scrollIntoView({ block: 'center' });
  summary.value?.focus({ preventScroll: true });
}
</script>

<template>
  <section ref="summary" class="panel summary experiment-summary" tabindex="-1" data-testid="pqc-experiment-summary">
    <div class="summary-heading">
      <h2>实验概览</h2>
      <span class="live-label">随选择更新</span>
    </div>
    <div class="summary-main">
      <span class="summary-number num" :class="{ invalid: !!store.submitReason }">
        {{ store.caseCount.toLocaleString() }}
      </span>
      <span class="summary-unit">个候选组合</span>
    </div>
    <div class="summary-formula" aria-label="签名参数数乘以 KEM 参数数乘以网络数">
      <div class="formula-part">
        <strong>{{ store.selectedAuthenticationIds.length }}</strong>
        <span>签名参数</span>
      </div>
      <span class="formula-times">×</span>
      <div class="formula-part">
        <strong>{{ store.selectedKeyEstablishmentIds.length }}</strong>
        <span>KEM 参数</span>
      </div>
      <span class="formula-times">×</span>
      <div class="formula-part">
        <strong>{{ store.selectedNetworkIds.length }}</strong>
        <span>网络条件</span>
      </div>
    </div>
    <dl class="summary-rows">
      <div>
        <dt>每组合周期采样</dt>
        <dd>
          {{ store.repetitions }}
          <small>次</small>
        </dd>
      </div>
      <div>
        <dt>计划完整周期</dt>
        <dd class="big-total">
          {{ calls.toLocaleString() }}
          <small>次</small>
        </dd>
      </div>
      <div>
        <dt>全实验重复发送总量</dt>
        <dd>
          {{ (calls * (store.workload?.item_count ?? 100)).toLocaleString() }}
          <small>条</small>
        </dd>
      </div>
      <div v-if="store.workload">
        <dt>每周期负载</dt>
        <dd>
          {{ store.workload.item_count.toLocaleString() }} 项 · {{ store.workload.request_count.toLocaleString() }} POST
        </dd>
      </div>
      <div v-if="store.workload">
        <dt>计划 HTTP 请求</dt>
        <dd>{{ (calls * store.workload.request_count).toLocaleString() }} 次</dd>
      </div>
    </dl>
    <div v-if="store.options?.limits" class="summary-limit" aria-hidden="true">
      <div
        class="summary-limit-fill"
        :class="{ error: calls > store.options.limits.repeats }"
        :style="{ width: `${Math.min(100, (calls / store.options.limits.repeats) * 100)}%` }"
      ></div>
    </div>
    <div v-if="store.options?.limits" class="summary-limit-label">
      <span>计划调用量</span>
      <span>{{ calls.toLocaleString() }} / {{ store.options.limits.repeats.toLocaleString() }} 次</span>
    </div>
    <div class="summary-configuration">
      <div class="mini-row">
        <TlsIcon name="shield" />
        <strong>{{ store.tlsMode === 'hybrid' ? '混合 TLS' : '纯 PQC TLS' }}</strong>
        <span v-if="store.tlsMode === 'hybrid'">· {{ store.classicalGroup.toUpperCase() }}</span>
      </div>
      <div class="mini-row">
        <TlsIcon name="clock" />
        <span>
          TLS 1.3 · {{ store.workload ? `每周期 ${store.workload.pool_size} 条连接` : '每次新连接 · 串行执行' }}
        </span>
      </div>
    </div>
    <p v-if="store.workload" class="summary-clarify">
      截止时间预算 {{ store.workloadBudget?.deadlineSeconds.toLocaleString() }} 秒。
    </p>
    <button type="button" class="btn" :disabled="disabled || store.previewLoading" @click="store.makePreview()">
      {{ store.previewLoading ? '正在预览' : '预览配置' }}
    </button>
    <p v-if="store.preview" class="summary-clarify" aria-live="polite">
      服务端已接受配置 · {{ store.preview.case_count }} 组 ·
      {{ store.preview.planned_messages.toLocaleString() }} 条消息
    </p>
    <button v-if="store.workload" type="button" class="btn" :disabled="disabled" @click="start(true)">
      验证传输（每组合 1 次）
    </button>
    <div
      id="tls-submit-status"
      class="compatibility"
      :class="{ error: !!store.submitReason, warning: !store.submitReason && store.runtimeNotices.length }"
    >
      <TlsIcon :name="store.submitReason || store.runtimeNotices.length ? 'alert' : 'info'" />
      <span>
        {{
          store.submitReason ||
          (store.runtimeNotices.length
            ? `${store.runtimeNotices.length} 项带运行诊断，可选择重试；实际执行仍可能失败。`
            : '配置完整。实际提交后检查运行环境并准备实验。')
        }}
      </span>
    </div>
    <ul v-if="store.blockingIssues.length > 1" class="invalid-list">
      <li v-for="(issue, index) in store.blockingIssues.slice(1)" :key="index">
        {{ issue.label ? `${issue.label}：` : '' }}{{ issue.message }}
        <button class="text-button" type="button" @click="emit('locate', issue.dimension)">
          {{ dimensionLabels[issue.dimension] }}
        </button>
      </li>
    </ul>
    <div v-if="canSelectLocal || store.workloadBudget?.exceeded" class="summary-configuration">
      <button
        v-if="canSelectLocal"
        class="btn btn-small"
        type="button"
        :disabled="store.starting || store.optionsLoading"
        @click="store.selectedNetworkIds = ['local']"
      >
        仅使用本地基线
      </button>
      <button
        v-if="store.workloadBudget?.exceeded && store.workloadBudget.maxRepetitions > 0"
        class="btn btn-small"
        type="button"
        :disabled="store.starting || store.optionsLoading"
        @click="store.repetitions = store.workloadBudget.maxRepetitions"
      >
        采样次数改为 {{ store.workloadBudget.maxRepetitions }} 次
      </button>
    </div>
    <button
      v-if="store.invalidSelections.length && store.options && !store.optionsLoading"
      class="text-button fix-invalid"
      type="button"
      :disabled="store.starting"
      @click="store.removeInvalidSelections()"
    >
      移除不兼容选择
    </button>
    <div v-if="store.settingsError" role="alert" class="dialog-callout error settings-error">
      <strong>创建实验失败</strong>
      {{ store.settingsError }}
    </div>
    <div class="summary-actions">
      <button ref="combinationTrigger" class="btn" type="button" @click="combinations = true">
        <TlsIcon name="list" class="icon-sm" />
        查看全部组合
      </button>
      <Teleport defer to=".tls-design" :disabled="!compact">
        <div :class="compact ? 'mobile-action tls-mobile-start' : 'summary-desktop-start'">
          <button v-if="compact" class="mobile-action-summary tls-mobile-count" type="button" @click="showSummary">
            <span class="compact-count" :class="{ invalid: !!store.submitReason }">
              <strong>{{ store.caseCount }}</strong>
              个组合
              <TlsIcon name="chevron" />
              <small>
                {{ store.submitReason ? '配置需调整 · 点此查看' : `计划 ${calls.toLocaleString()} 次 TLS 调用` }}
              </small>
            </span>
          </button>
          <button
            class="btn btn-primary summary-primary"
            type="button"
            :disabled="disabled"
            aria-describedby="tls-submit-status"
            data-testid="pqc-experiment-start"
            @click="start()"
          >
            <TlsIcon name="play" class="icon-sm" />
            {{ store.startPhase }}
          </button>
        </div>
      </Teleport>
    </div>
    <p class="summary-notice" aria-hidden="true">&nbsp;</p>
    <span class="sr-only" aria-live="polite" aria-atomic="true">
      {{ store.caseCount }} 个候选组合，{{ calls }} 次 TLS 调用。
    </span>
    <CombinationDrawer v-model:show="combinations" @closed="combinationTrigger?.focus()" />
  </section>
</template>
