<script setup lang="ts">
import { computed } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmMenu from './AlgorithmMenu.vue';
const store = usePqcExperimentStore();
const signatures = computed(() =>
  store.signatureChoices.map(item => ({ ...item, value: item.id, collection: item.collection ?? '经典' }))
);
const kems = computed(() =>
  store.kemChoices.map(item => ({
    ...item,
    value: item.id,
    collection: item.collection ?? '经典'
  }))
);
</script>

<template>
  <div class="lab-stack">
    <AlgorithmMenu
      v-model:selected="store.selectedAuthenticationIds"
      title="签名算法"
      description="用于 TLS 握手中的服务器身份认证。"
      :items="signatures"
      :disabled="store.starting"
      data-testid="pqc-signature-cards"
    />
    <AlgorithmMenu
      v-model:selected="store.selectedKeyEstablishmentIds"
      title="KEM 算法"
      description="用于 TLS 密钥建立，与签名算法独立选择。"
      :items="kems"
      :disabled="store.starting"
      data-testid="pqc-kem-menu"
    />
  </div>
</template>
