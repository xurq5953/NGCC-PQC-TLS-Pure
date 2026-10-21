<script setup lang="ts">
import { computed, ref } from 'vue';
import type { AlgorithmSelection, SignatureOption } from '@/service/pqc/generated/contracts';
import { signatureKey, usePqcExperimentStore } from '@/service/pqc/experiment-store';

const store = usePqcExperimentStore();
const more = ref(false);
const search = ref('');
const security = ref<string | null>(null);
const expanded = ref(false);
const classifications = computed(() => [
  ...new Map(
    (store.options?.signatures ?? []).map(item => [
      item.security_classification.classification_id,
      { label: item.security_classification.label, value: item.security_classification.classification_id }
    ])
  ).values()
]);
const visible = computed(() =>
  (store.options?.signatures ?? []).filter(
    item =>
      (!security.value || item.security_classification.classification_id === security.value) &&
      label(item).toLowerCase().includes(search.value.toLowerCase())
  )
);
const families = computed(() => [...new Set(visible.value.map(item => item.selection.algorithm_id))]);
const compact = computed(() =>
  (store.options?.signatures ?? []).filter(item => item.capability.available || selected(item.selection)).slice(0, 6)
);
const selectedLabels = computed(() =>
  expanded.value ? store.selectedSignatures : store.selectedSignatures.slice(0, 3)
);
function label(item: SignatureOption): string {
  return `${item.selection.algorithm_id} ${item.selection.parameter_set_id} · ${item.selection.implementation_id}`;
}
function selected(value: AlgorithmSelection): boolean {
  return store.selectedSignatures.some(item => signatureKey(item) === signatureKey(value));
}
function toggle(value: AlgorithmSelection, checked: boolean): void {
  if (store.starting) return;
  store.selectedSignatures = store.selectedSignatures.filter(item => signatureKey(item) !== signatureKey(value));
  if (checked) store.selectedSignatures.push({ ...value });
}
function selectVisible(): void {
  for (const item of visible.value)
    if (item.capability.available && !selected(item.selection)) toggle(item.selection, true);
}
function toggleKey(id: string, checked: boolean): void {
  if (store.starting) return;
  store.selectedKeyEstablishmentIds = store.selectedKeyEstablishmentIds.filter(value => value !== id);
  if (checked) store.selectedKeyEstablishmentIds.push(id);
}
function toggleAuth(id: string, checked: boolean): void {
  if (store.starting) return;
  store.selectedAuthenticationIds = store.selectedAuthenticationIds.filter(value => value !== id);
  if (checked) store.selectedAuthenticationIds.push(id);
}
</script>

<template>
  <div class="space-y-5">
    <div>
      <h3 class="mb-2 font-medium">消息签名</h3>
      <div class="flex flex-wrap items-center gap-3">
        <NCheckbox
          v-for="item in compact"
          :key="signatureKey(item.selection)"
          :checked="selected(item.selection)"
          :disabled="store.starting || (!item.capability.available && !selected(item.selection))"
          @update:checked="checked => toggle(item.selection, checked)"
        >
          {{ label(item) }}
        </NCheckbox>
        <NButton size="small" :disabled="store.starting" @click="more = true">更多参数</NButton>
      </div>
      <div class="mt-3 flex flex-wrap gap-2">
        <NTag
          v-for="sig in selectedLabels"
          :key="signatureKey(sig)"
          :closable="!store.starting"
          @close="toggle(sig, false)"
        >
          {{ sig.algorithm_id }} {{ sig.parameter_set_id }} · {{ sig.implementation_id
          }}{{
            !store.options?.signatures.find(item => signatureKey(item.selection) === signatureKey(sig))?.capability
              .available
              ? ' · 已失效'
              : ''
          }}
        </NTag>
        <NButton v-if="store.selectedSignatures.length > 3" text @click="expanded = !expanded">
          {{ expanded ? '收起' : `+${store.selectedSignatures.length - 3}项` }}
        </NButton>
      </div>
    </div>
    <div>
      <h3 class="mb-2 font-medium">TLS 密钥建立</h3>
      <div class="flex flex-wrap gap-3">
        <NCheckbox
          v-for="item in store.options?.key_establishments ?? []"
          :key="item.id"
          :checked="store.selectedKeyEstablishmentIds.includes(item.id)"
          :disabled="store.starting || (!item.available && !store.selectedKeyEstablishmentIds.includes(item.id))"
          @update:checked="checked => toggleKey(item.id, checked)"
        >
          {{ item.label }}{{ !item.available ? ' · 暂不可用' : '' }}
        </NCheckbox>
        <NTag
          v-for="id in store.selectedKeyEstablishmentIds.filter(
            id => !store.options?.key_establishments.some(item => item.id === id)
          )"
          :key="id"
          :closable="!store.starting"
          @close="toggleKey(id, false)"
        >
          {{ id }} · 已失效
        </NTag>
      </div>
    </div>
    <div>
      <h3 class="mb-2 font-medium">TLS 身份认证</h3>
      <div class="flex flex-wrap gap-3">
        <NCheckbox
          v-for="item in store.options?.tls_authentications ?? []"
          :key="item.id"
          :checked="store.selectedAuthenticationIds.includes(item.id)"
          :disabled="store.starting || (!item.available && !store.selectedAuthenticationIds.includes(item.id))"
          @update:checked="checked => toggleAuth(item.id, checked)"
        >
          {{ item.label }}{{ !item.available ? ' · 暂不可用' : '' }}
        </NCheckbox>
        <NTag
          v-for="id in store.selectedAuthenticationIds.filter(
            id => !store.options?.tls_authentications.some(item => item.id === id)
          )"
          :key="id"
          :closable="!store.starting"
          @close="toggleAuth(id, false)"
        >
          {{ id }} · 已失效
        </NTag>
      </div>
      <p class="mt-1 text-gray-500">消息签名与 TLS 身份认证各自独立。</p>
    </div>
    <NCollapse>
      <NCollapseItem title="技术详情">
        <div
          v-for="item in store.options?.signatures.filter(item => selected(item.selection)) ?? []"
          :key="signatureKey(item.selection)"
          class="mb-2 break-all"
        >
          {{ label(item) }} · 请求 {{ item.capability.requested_implementation }} / 实际
          {{ item.capability.actual_implementation }} · build {{ item.capability.build_id }} ·
          {{ item.security_classification.source_ref }}
        </div>
        <div
          v-for="item in store.options?.key_establishments.filter(item =>
            store.selectedKeyEstablishmentIds.includes(item.id)
          ) ?? []"
          :key="item.id"
        >
          {{ item.id }} · {{ item.label }} · {{ item.available ? '绑定已验证' : item.reason }}
        </div>
      </NCollapseItem>
    </NCollapse>
  </div>
  <NDrawer v-model:show="more" :width="640" :auto-focus="false" style="max-width: 100vw">
    <NDrawerContent title="消息签名参数" closable>
      <NInput v-model:value="search" placeholder="搜索名称或实现" clearable class="mb-3" />
      <NSelect v-model:value="security" :options="classifications" clearable placeholder="安全分类" class="mb-3" />
      <NButton :disabled="store.starting" class="mb-4" @click="selectVisible">全选当前可用项</NButton>
      <section v-for="family in families" :key="family" class="mb-5">
        <h3 class="mb-2 font-medium">{{ family }}</h3>
        <div
          v-for="item in visible.filter(item => item.selection.algorithm_id === family)"
          :key="signatureKey(item.selection)"
          class="mb-3"
        >
          <NCheckbox
            :checked="selected(item.selection)"
            :disabled="store.starting || (!item.capability.available && !selected(item.selection))"
            @update:checked="checked => toggle(item.selection, checked)"
          >
            {{ label(item) }}
          </NCheckbox>
          <p class="text-gray-500">
            {{ item.security_classification.label }} ·
            {{ item.capability.available ? '可用' : item.capability.reason_code }}
          </p>
        </div>
      </section>
    </NDrawerContent>
  </NDrawer>
</template>
