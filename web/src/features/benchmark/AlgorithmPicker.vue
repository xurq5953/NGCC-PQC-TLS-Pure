<script setup lang="ts">
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmMenu from './AlgorithmMenu.vue';
const store = usePqcExperimentStore();
</script>

<template>
  <div class="algorithm-grid">
    <AlgorithmMenu
      v-model:selected="store.selectedAuthenticationIds"
      dimension="signature"
      title="签名算法"
      description="服务器身份认证 · 参数可多选"
      :items="store.signatureChoices"
      :disabled="store.starting"
      :loading="store.optionsLoading"
      :catalog-loaded="!!store.options"
      data-testid="pqc-signature-cards"
    />
    <AlgorithmMenu
      v-model:selected="store.selectedKeyEstablishmentIds"
      dimension="kem"
      title="KEM 算法"
      description="TLS 密钥建立 · 参数可多选"
      :items="store.kemChoices"
      :disabled="store.starting"
      :loading="store.optionsLoading"
      :catalog-loaded="!!store.options"
      data-testid="pqc-kem-menu"
    />
  </div>
</template>
