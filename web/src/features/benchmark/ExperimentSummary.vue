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
  <NCard title="实验摘要" size="small">
    <p class="mb-2">{{ count }} 个组合</p>
    <p class="mb-4">{{ count * store.repetitions * 100 }} 条计划处理 · 每组合执行{{ store.repetitions }}次</p>
    <p class="mb-3 text-gray-500">100条/请求 · 新连接 · 串行</p>
    <p v-if="store.datasetSource === 'auto'" class="mb-3">数据将在开始时准备</p>
    <p v-else class="mb-3">
      {{
        store.previewLoading ? '正在校验配置…' : store.preview?.can_execute ? '最近配置校验通过' : '等待有效配置校验'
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
  </NCard>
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
