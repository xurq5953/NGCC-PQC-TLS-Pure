<script setup lang="ts">
import { computed, ref } from 'vue';
import type { AlgorithmSelection, SignatureOption } from '@/service/pqc/generated/contracts';
import { signatureKey, usePqcExperimentStore } from '@/service/pqc/experiment-store';

const store = usePqcExperimentStore();
const search = ref('');
const security = ref<string | null>(null);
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
      signatureKey(item.selection).toLowerCase().includes(search.value.toLowerCase())
  )
);
const families = computed(() =>
  [...new Set(visible.value.map(item => item.selection.algorithm_id))].map(name => ({
    name,
    items: visible.value.filter(item => item.selection.algorithm_id === name)
  }))
);
const unavailableSelected = computed(() =>
  store.selectedSignatures.some(
    sig =>
      !store.options?.signatures.find(item => signatureKey(item.selection) === signatureKey(sig))?.capability.available
  )
);
function selected(value: AlgorithmSelection): boolean {
  return store.selectedSignatures.some(item => signatureKey(item) === signatureKey(value));
}
function toggle(value: AlgorithmSelection, checked: boolean): void {
  if (store.starting) return;
  store.selectedSignatures = store.selectedSignatures.filter(item => signatureKey(item) !== signatureKey(value));
  if (checked) store.selectedSignatures.push({ ...value });
}
function familySelected(items: SignatureOption[]): boolean {
  const available = items.filter(item => item.capability.available);
  return available.length > 0 && available.every(item => selected(item.selection));
}
function toggleFamily(items: SignatureOption[], checked: boolean): void {
  for (const item of items) if (item.capability.available || !checked) toggle(item.selection, checked);
}
function toggleChoice(kind: 'key' | 'auth', id: string, checked: boolean): void {
  if (store.starting) return;
  const name = kind === 'key' ? 'selectedKeyEstablishmentIds' : 'selectedAuthenticationIds';
  store[name] = store[name].filter(value => value !== id);
  if (checked) store[name].push(id);
}
const choiceSections = computed(() => [
  {
    kind: 'key' as const,
    title: 'TLS 密钥建立',
    number: '02',
    description: '消息签名与 TLS 密钥建立分别选择，再组合执行。',
    items: store.options?.key_establishments ?? [],
    selected: store.selectedKeyEstablishmentIds
  },
  {
    kind: 'auth' as const,
    title: 'TLS 身份认证',
    number: '03',
    description: '独立选择服务器认证方式，保留证书与协议绑定校验。',
    items: store.options?.tls_authentications ?? [],
    selected: store.selectedAuthenticationIds
  }
]);
</script>

<template>
  <div class="lab-stack">
    <section class="lab-panel" data-testid="pqc-signature-cards">
      <header class="lab-section-heading">
        <span class="lab-number">01</span>
        <div>
          <h3>业务签名</h3>
          <p>选择算法参数与实现，可同时比较多个配置。</p>
        </div>
        <span class="lab-count">已选 {{ store.selectedSignatures.length }} 项</span>
      </header>
      <div class="lab-toolbar">
        <NInput v-model:value="search" placeholder="搜索算法、参数或实现" clearable :disabled="store.starting" />
        <NSelect
          v-model:value="security"
          :options="classifications"
          placeholder="全部安全分类"
          clearable
          :disabled="store.starting"
        />
      </div>
      <div class="lab-choice-grid">
        <section
          v-for="family in families"
          :key="family.name"
          class="signature-family"
          :class="{ selected: family.items.some(item => selected(item.selection)) }"
        >
          <header class="family-heading">
            <strong>{{ family.name }}</strong>
            <NCheckbox
              :checked="familySelected(family.items)"
              :indeterminate="!familySelected(family.items) && family.items.some(item => selected(item.selection))"
              :disabled="
                store.starting || !family.items.some(item => item.capability.available || selected(item.selection))
              "
              :aria-label="`选择 ${family.name} 当前可用项`"
              @update:checked="checked => toggleFamily(family.items, checked)"
            >
              {{ family.items.filter(item => selected(item.selection)).length }}/{{ family.items.length }}
            </NCheckbox>
          </header>
          <div v-for="item in family.items" :key="signatureKey(item.selection)" class="signature-option">
            <div class="signature-label">
              <NCheckbox
                :checked="selected(item.selection)"
                :disabled="store.starting || (!item.capability.available && !selected(item.selection))"
                @update:checked="checked => toggle(item.selection, checked)"
              >
                {{ item.selection.parameter_set_id }}
              </NCheckbox>
              <span class="implementation-badge">{{ item.selection.implementation_id }}</span>
            </div>
            <p class="lab-muted">
              {{ item.security_classification.label
              }}{{ !item.capability.available ? ` · ${item.capability.reason_code ?? '暂不可用'}` : '' }}
            </p>
            <details>
              <summary>实现与能力信息</summary>
              <p class="lab-muted">
                请求 {{ item.capability.requested_implementation }} / 实际
                {{ item.capability.actual_implementation ?? '—' }} · build {{ item.capability.build_id }} ·
                {{ item.security_classification.source_ref }}
              </p>
            </details>
          </div>
        </section>
      </div>
      <NEmpty v-if="!families.length && !store.optionsLoading" description="没有匹配的算法；已选配置保持不变" />
      <details class="mt-4" :open="Boolean(search || security) || unavailableSelected">
        <summary class="cursor-pointer lab-muted">查看 / 移除已选项</summary>
        <div class="lab-toolbar">
          <span class="lab-muted">已选签名</span>
          <NButton text size="small" :disabled="store.starting" @click="store.selectedSignatures = []">清空</NButton>
        </div>
        <div class="flex flex-wrap gap-2">
          <NTag
            v-for="sig in store.selectedSignatures"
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
        </div>
      </details>
    </section>
    <section v-for="section in choiceSections" :key="section.kind" class="lab-panel">
      <header class="lab-section-heading">
        <span class="lab-number">{{ section.number }}</span>
        <div>
          <h3>{{ section.title }}</h3>
          <p>{{ section.description }}</p>
        </div>
      </header>
      <div class="lab-choice-grid">
        <div
          v-for="item in section.items"
          :key="item.id"
          class="lab-choice"
          :class="{ selected: section.selected.includes(item.id) }"
        >
          <NCheckbox
            :checked="section.selected.includes(item.id)"
            :disabled="store.starting || (!item.available && !section.selected.includes(item.id))"
            @update:checked="checked => toggleChoice(section.kind, item.id, checked)"
          >
            {{ item.label }}
          </NCheckbox>
          <p v-if="item.id !== item.label">{{ item.id }}</p>
          <p>{{ item.available ? '绑定已验证' : (item.reason ?? '暂不可用') }}</p>
        </div>
      </div>
      <NTag
        v-for="id in section.selected.filter(id => !section.items.some(item => item.id === id))"
        :key="id"
        :closable="!store.starting"
        @close="toggleChoice(section.kind, id, false)"
      >
        {{ id }} · 已失效
      </NTag>
    </section>
  </div>
</template>

<style scoped>
.signature-family {
  align-self: start;
  min-width: 0;
  border: 1px solid var(--lab-border);
  border-radius: 8px;
  overflow: hidden;
}
.signature-family.selected {
  border-color: var(--lab-primary);
}
.family-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 14px 16px;
  background: color-mix(in srgb, var(--lab-primary) 3%, var(--lab-surface));
}
.signature-option {
  padding: 14px 16px;
  border-top: 1px solid var(--lab-border);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.signature-label {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.signature-option p {
  margin: 5px 0;
  font-size: 11px;
}
.implementation-badge {
  padding: 1px 5px;
  border: 1px solid var(--lab-border);
  border-radius: 3px;
  color: var(--lab-muted);
  font-size: 10px;
}
.signature-option summary {
  margin-top: 10px;
  color: var(--lab-muted);
  cursor: pointer;
  font-size: 11px;
}
</style>
