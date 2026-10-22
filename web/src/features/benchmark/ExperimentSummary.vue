<script setup lang="ts">
import { computed, ref } from 'vue';
import { signatureKey, usePqcExperimentStore } from '@/service/pqc/experiment-store';
const store = usePqcExperimentStore();
defineProps<{ compact: boolean }>();
const emit = defineEmits<{ submitted: [id: string] }>();
const combinations = ref(false);
const count = computed(() => store.caseCount);
const caseRows = computed(() =>
  store.selectedSignatures.flatMap(signature =>
    store.selectedKeyEstablishmentIds.flatMap(key =>
      store.selectedAuthenticationIds.flatMap(auth =>
        store.selectedNetworkIds.map(network => ({ signature, key, auth, network }))
      )
    )
  )
);
async function start(): Promise<void> {
  const id = await store.start();
  if (id) emit('submitted', id);
}
</script>

<template>
  <div>
    <section class="lab-panel" data-testid="pqc-experiment-summary">
      <h3 class="mb-6 font-medium">实验概览</h3>
      <div class="lab-summary-number">{{ count }}</div>
      <p class="lab-muted">待执行组合</p>
      <dl class="lab-summary-rows">
        <div>
          <dt>签名配置</dt>
          <dd>{{ store.selectedSignatures.length }}</dd>
        </div>
        <div>
          <dt>密钥建立</dt>
          <dd>{{ store.selectedKeyEstablishmentIds.length }}</dd>
        </div>
        <div>
          <dt>TLS 认证 / 网络</dt>
          <dd>{{ store.selectedAuthenticationIds.length }} / {{ store.selectedNetworkIds.length }}</dd>
        </div>
        <div>
          <dt>每组合 TLS 调用</dt>
          <dd>{{ store.repetitions }}</dd>
        </div>
        <div>
          <dt>计划 TLS 调用</dt>
          <dd>{{ count * store.repetitions }}</dd>
        </div>
        <div>
          <dt>计划处理指令</dt>
          <dd>{{ count * store.repetitions * 100 }}</dd>
        </div>
      </dl>
      <p class="lab-callout">签名 → TLS 传输 → 接收端验签</p>
      <p class="lab-muted my-3">100 条 / 请求 · 新连接 · 串行</p>
      <p class="lab-muted mb-4" role="status">
        {{
          store.previewLoading
            ? '正在校验配置…'
            : store.preview?.can_execute
              ? '组合已校验，可以开始'
              : '等待有效配置校验'
        }}
      </p>
      <NButton class="mb-4" size="small" @click="combinations = true">查看全部组合</NButton>
      <NAlert v-if="store.settingsError || store.datasetError" type="error" class="mb-3">
        {{ store.settingsError ?? store.datasetError }}
      </NAlert>
      <p v-if="store.submitReason" class="mb-3" role="status">{{ store.submitReason }}</p>
      <Teleport to="body" :disabled="!compact">
        <div :class="{ 'mobile-start': compact }">
          <NButton
            type="primary"
            block
            :disabled="!!store.submitReason || store.starting || store.creating"
            :loading="store.starting"
            data-testid="pqc-experiment-start"
            @click="start"
          >
            {{ store.startPhase }}
          </NButton>
        </div>
      </Teleport>
    </section>
    <NDrawer v-model:show="combinations" :width="640" style="max-width: 100vw">
      <NDrawerContent title="全部组合" closable>
        <p class="mb-3">
          {{
            store.datasetSource === 'auto'
              ? '待生成数据 · 100条'
              : (store.knownDatasets[store.selectedDatasetIds[0] ?? '']?.display_name ?? '数据不可访问')
          }}
        </p>
        <p v-for="(item, index) in caseRows" :key="index" class="mb-3 break-words">
          {{ signatureKey(item.signature) }} ·
          {{ store.options?.key_establishments.find(choice => choice.id === item.key)?.label ?? item.key }} ·
          {{ store.options?.tls_authentications.find(choice => choice.id === item.auth)?.label ?? item.auth }} ·
          {{ store.options?.network_profiles.find(choice => choice.id === item.network)?.label ?? item.network }}
        </p>
      </NDrawerContent>
    </NDrawer>
  </div>
</template>

<style scoped>
.mobile-start {
  position: fixed;
  inset: auto 0 0;
  padding: 12px 24px;
  background: var(--card-color, #fff);
  box-shadow: 0 -1px 6px #0001;
  z-index: 1000;
}
:global(.dark) .mobile-start {
  background: #18181c;
}
</style>
