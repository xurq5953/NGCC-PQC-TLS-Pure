<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { useResizeObserver } from '@vueuse/core';
import type { Choice } from '@/service/pqc/benchmark-api';
import TlsIcon from './TlsIcon.vue';
import { collectionName, matchesChoice } from '@/service/pqc/tls-settings-state';

const props = defineProps<{
  title: string;
  description: string;
  items: Choice[];
  selected: string[];
  disabled?: boolean;
  loading?: boolean;
  catalogLoaded?: boolean;
  dimension: 'signature' | 'kem';
}>();
const emit = defineEmits<{ 'update:selected': [values: string[]] }>();
const category = ref('全部');
const query = ref('');
const onlySelected = ref(false);
const expanded = ref(new Set(['ML-DSA', 'ML-KEM']));
const selectionExpanded = ref(false);
const chips = ref<HTMLElement | null>(null);
const chipLimit = ref(Infinity);
const categories = computed(() => [
  '全部',
  ...['NIST', 'NGCC', '经典', '其他'].filter(name => props.items.some(item => collectionName(item) === name))
]);
const filtered = computed(() =>
  props.items.filter(
    item =>
      (category.value === '全部' || collectionName(item) === category.value) &&
      (!onlySelected.value || props.selected.includes(item.id)) &&
      matchesChoice(item, query.value)
  )
);
const families = computed(() =>
  [...new Set(filtered.value.map(item => item.family || item.label))].map(name => ({
    name,
    variants: filtered.value.filter(item => (item.family || item.label) === name)
  }))
);
const selectedItems = computed(() =>
  props.selected
    .map(id => ({ id, item: props.items.find(item => item.id === id) }))
    .sort((a, b) => Number(Boolean(a.item?.available)) - Number(Boolean(b.item?.available)))
);
const invalid = computed(() => selectedItems.value.filter(row => !row.item?.available));
const additions = computed(() => filtered.value.filter(item => item.available && !props.selected.includes(item.id)));
const editable = computed(() => !props.disabled && !props.loading);
function displayVersion(version: string): string {
  if (/^[0-9a-f]{64}$/i.test(version)) return `SHA-256 ${version.slice(0, 12)}`;
  if (/^[0-9a-f]{40}$/i.test(version)) return `Git ${version.slice(0, 12)}`;
  return version;
}
function toggle(id: string): void {
  if (!editable.value) return;
  if (props.selected.includes(id))
    emit(
      'update:selected',
      props.selected.filter(value => value !== id)
    );
  else if (props.items.find(item => item.id === id)?.available) emit('update:selected', [...props.selected, id]);
}
function toggleFamily(name: string): void {
  const next = new Set(expanded.value);
  if (next.has(name)) next.delete(name);
  else next.add(name);
  expanded.value = next;
}
function clearFilters(): void {
  category.value = '全部';
  query.value = '';
  onlySelected.value = false;
}
async function measureChips(): Promise<void> {
  chipLimit.value = Infinity;
  await nextTick();
  const buttons = Array.from(chips.value?.querySelectorAll<HTMLElement>('.selection-chip') ?? []);
  const top = buttons[0]?.offsetTop ?? 0;
  const firstHeight = buttons[0]?.offsetHeight ?? 25;
  const index = buttons.findIndex(button => button.offsetTop > top + firstHeight + 8);
  chipLimit.value = index < 0 ? Infinity : index;
}
let chipWidth = 0;
useResizeObserver(chips, entries => {
  const width = entries[0]?.contentRect.width ?? 0;
  if (width !== chipWidth) {
    chipWidth = width;
    void measureChips();
  }
});
watch(selectedItems, () => void measureChips(), { flush: 'post' });
watch(query, value => {
  if (value.trim()) expanded.value = new Set([...expanded.value, ...families.value.map(family => family.name)]);
});
</script>

<template>
  <section
    class="panel algorithm-panel algorithm-menu"
    :class="dimension === 'signature' ? 'signature' : 'kem'"
    :aria-labelledby="`${dimension}-title`"
  >
    <div class="algorithm-head">
      <div class="algorithm-title">
        <span class="type-icon"><TlsIcon :name="dimension === 'signature' ? 'sign' : 'key'" /></span>
        <div>
          <h2 :id="`${dimension}-title`" tabindex="-1">{{ title }}</h2>
          <p>{{ description }}</p>
        </div>
      </div>
      <span class="selection-count">已选 {{ selected.length }}</span>
    </div>
    <div class="algorithm-tools">
      <div class="filter-tabs algorithm-categories" role="group" :aria-label="`${title}分类`">
        <button
          v-for="name in categories"
          :key="name"
          class="filter-tab"
          type="button"
          :aria-pressed="category === name"
          :disabled="disabled"
          @click="category = name"
        >
          {{ name }}
        </button>
      </div>
      <div class="search-row">
        <label class="search algorithm-search">
          <span class="sr-only">搜索{{ title }}（{{ category }}）</span>
          <TlsIcon name="search" />
          <input
            v-model="query"
            type="search"
            :placeholder="category === '全部' ? '搜索算法、参数或 ID' : `在 ${category} 中搜索`"
            :disabled="disabled"
          />
        </label>
        <label class="only-selected">
          <input v-model="onlySelected" type="checkbox" :disabled="disabled" />
          仅看已选
        </label>
      </div>
      <div class="selection-tools">
        <span class="results-count">{{ families.length }} 个算法 / {{ filtered.length }} 个参数</span>
        <div class="selection-tool-actions">
          <button
            class="text-button"
            type="button"
            :disabled="!editable || !additions.length"
            :aria-label="`全选当前结果，新增 ${additions.length} 项`"
            @click="emit('update:selected', [...selected, ...additions.map(item => item.id)])"
          >
            全选当前可选项
          </button>
          <button
            class="text-button"
            type="button"
            :disabled="!editable || !selected.length"
            @click="emit('update:selected', [])"
          >
            清空
          </button>
        </div>
      </div>
    </div>
    <div class="algorithm-list" role="group" :aria-label="`${title}参数选择`" :aria-busy="loading">
      <p v-if="loading && !items.length" class="empty-results" role="status">正在读取算法目录…</p>
      <div v-else-if="!families.length" class="empty-results">
        <TlsIcon name="search" />
        <p>未找到符合当前筛选的项</p>
        <button class="text-button" type="button" @click="clearFilters">清除筛选</button>
      </div>
      <div v-for="(family, index) in families" :key="family.name" class="family">
        <button
          class="family-toggle"
          type="button"
          :aria-expanded="expanded.has(family.name)"
          :aria-controls="`${dimension}-family-${index}`"
          @click="toggleFamily(family.name)"
        >
          <TlsIcon name="chevron" class="chevron" />
          <span class="family-name">{{ family.name }}</span>
          <span v-if="family.variants.some(item => selected.includes(item.id))" class="family-selected">
            已选 {{ family.variants.filter(item => selected.includes(item.id)).length }}
          </span>
          <span class="family-origin">{{ collectionName(family.variants[0]!) }}</span>
        </button>
        <div v-show="expanded.has(family.name)" :id="`${dimension}-family-${index}`">
          <div
            v-for="item in family.variants"
            :key="item.id"
            class="parameter parameter-row"
            :class="{
              selected: selected.includes(item.id),
              invalid: !item.available && selected.includes(item.id),
              unavailable: !item.available
            }"
          >
            <label class="parameter-label">
              <input
                type="checkbox"
                :checked="selected.includes(item.id)"
                :disabled="!editable || (!item.available && !selected.includes(item.id))"
                @change="toggle(item.id)"
              />
              <span class="parameter-name">
                {{ item.label }}
                <template v-if="item.parameter_set && !item.label.includes(item.parameter_set)">
                  {{ item.parameter_set }}
                </template>
              </span>
              <span
                v-if="
                  item.collection === '经典' ||
                  item.collection === 'NIST' ||
                  (item.security_bits ?? item.claimed_security_bits) != null
                "
                class="level"
              >
                {{
                  item.collection === '经典'
                    ? '经典认证'
                    : item.collection === 'NIST'
                      ? item.security_level == null
                        ? '—'
                        : `NIST 类别 ${item.security_level}`
                      : (item.security_bits ?? item.claimed_security_bits) != null
                        ? `${item.security_bits ?? item.claimed_security_bits} bit`
                        : item.parameter_set || '—'
                }}
              </span>
            </label>
            <div
              v-if="item.implementation_version"
              class="parameter-meta implementation-meta"
              :title="item.implementation_version"
            >
              <span v-if="item.algorithm_standard">{{ item.algorithm_standard }}</span>
              <span>{{ item.implementation_source === 'native' ? 'TLS 库原生实现' : '共享参考实现' }}</span>
              <span>{{ displayVersion(item.implementation_version) }}</span>
            </div>
            <div
              v-if="
                item.collection === 'NGCC' &&
                ((item.quantum_security_bits ?? item.claimed_quantum_security_bits) != null ||
                  item.uses_iccs ||
                  item.hash_backend)
              "
              class="parameter-meta"
            >
              <span v-if="(item.quantum_security_bits ?? item.claimed_quantum_security_bits) != null">
                量子 {{ item.quantum_security_bits ?? item.claimed_quantum_security_bits }} bit
              </span>
              <span v-if="item.uses_iccs">ICCS</span>
              <span v-if="item.hash_backend">{{ item.hash_backend }}</span>
            </div>
            <div v-if="item.security_strengths?.length" class="parameter-meta">
              <span v-for="strength in item.security_strengths" :key="strength.model">
                {{ strength.model }}
                <template v-if="strength.classical_bits != null">{{ strength.classical_bits }} bit</template>
                <template v-if="strength.quantum_bits != null">量子 {{ strength.quantum_bits }} bit</template>
                <template v-if="strength.value != null">{{ strength.value }} {{ strength.unit }}</template>
              </span>
            </div>
            <details v-if="!item.available || item.runtime_issue" class="parameter-details">
              <summary
                :class="
                  !item.available && selected.includes(item.id)
                    ? 'parameter-help error'
                    : item.runtime_issue
                      ? 'parameter-help warning'
                      : 'parameter-help'
                "
              >
                {{ !item.available ? item.reason || '当前不可用' : '运行诊断 · 允许重试' }} · 详情
              </summary>
              <p v-if="!item.available">{{ item.reason }}</p>
              <p v-if="item.runtime_issue">{{ item.runtime_issue }}；允许重试。</p>
            </details>
          </div>
        </div>
      </div>
    </div>
    <div class="selected-area">
      <div class="selected-area-title">
        <span>已选参数 · 跨分类保留</span>
        <span v-if="invalid.length && catalogLoaded && !loading" class="invalid-count">
          {{ invalid.length }} 项待修正
        </span>
      </div>
      <div ref="chips" class="selection-chips algorithm-selected">
        <span v-if="!selected.length" class="empty-selected">尚未选择参数集，可多选</span>
        <button
          v-for="(row, index) in selectedItems"
          v-show="selectionExpanded || index < chipLimit"
          :key="row.id"
          class="chip selection-chip"
          :class="{ invalid: !row.item?.available && catalogLoaded && !loading }"
          type="button"
          :disabled="!editable"
          :aria-label="`移除 ${row.item?.label ?? row.id}`"
          :title="row.item?.reason || row.id"
          @click="toggle(row.id)"
        >
          <span class="chip-text">
            {{
              row.item?.label ?? `${row.id} · ${loading ? '目录读取中' : catalogLoaded ? '目录项已失效' : '待目录确认'}`
            }}
          </span>
          <TlsIcon name="close" />
        </button>
      </div>
      <button
        v-if="chipLimit < selected.length"
        class="text-button selected-more"
        type="button"
        :aria-expanded="selectionExpanded"
        @click="selectionExpanded = !selectionExpanded"
      >
        {{ selectionExpanded ? '收起已选参数' : `展开其余 ${selected.length - chipLimit} 项` }}
      </button>
      <button
        v-if="invalid.length && editable && catalogLoaded"
        class="text-button selected-more"
        type="button"
        @click="
          emit(
            'update:selected',
            selected.filter(id => !invalid.some(row => row.id === id))
          )
        "
      >
        移除本栏失效项
      </button>
    </div>
    <div class="catalog-foot" aria-hidden="true">&nbsp;</div>
  </section>
</template>
