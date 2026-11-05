<script setup lang="ts">
import { computed, ref } from 'vue';
interface Item {
  value: string;
  label: string;
  family?: string;
  parameter_set?: string;
  collection: string;
  available: boolean;
  reason?: string | null;
  runtime_issue?: string | null;
  security_level?: number | null;
  claimed_security_bits?: number | null;
  uses_iccs?: boolean;
}
const props = defineProps<{
  title: string;
  description: string;
  items: Item[];
  selected: string[];
  disabled?: boolean;
}>();
const emit = defineEmits<{ 'update:selected': [values: string[]] }>();
const category = ref('NIST');
const query = ref('');
const family = ref('');
const categories = computed(() =>
  ['NGCC', 'NIST', '经典', '其他'].filter(name => props.items.some(item => item.collection === name))
);
const active = computed(() => (categories.value.includes(category.value) ? category.value : categories.value[0]));
const families = computed(() => {
  const rows = props.items.filter(item => item.collection === active.value);
  return [...new Set(rows.map(item => item.family || item.label))]
    .map(name => ({ name, variants: rows.filter(item => (item.family || item.label) === name) }))
    .filter(item =>
      `${item.name} ${item.variants.map(row => row.parameter_set || '').join(' ')}`
        .toLowerCase()
        .includes(query.value.trim().toLowerCase())
    );
});
const current = computed(() => families.value.find(item => item.name === family.value) ?? families.value[0]);
function toggle(value: string): void {
  if (props.disabled) return;
  const selected = props.selected.includes(value);
  if (!selected && !props.items.find(item => item.value === value)?.available) return;
  emit('update:selected', selected ? props.selected.filter(item => item !== value) : [...props.selected, value]);
}
function choose(name: string, variants: Item[]): void {
  family.value = name;
  if (variants.length === 1 && variants[0]?.available && !props.selected.includes(variants[0].value)) {
    toggle(variants[0].value);
  }
}
</script>

<template>
  <section class="lab-panel algorithm-menu">
    <header>
      <div>
        <h3>{{ title }}</h3>
        <p class="lab-muted">{{ description }}</p>
      </div>
      <span class="lab-count">已选 {{ selected.length }}</span>
    </header>
    <div class="algorithm-categories" role="group" :aria-label="`${title}分类`">
      <button
        v-for="name in categories"
        :key="name"
        type="button"
        :aria-pressed="active === name"
        :disabled="disabled"
        @click="category = name"
      >
        {{ name }}
      </button>
    </div>
    <label class="algorithm-search">
      <span class="sr-only">搜索{{ title }}</span>
      <input v-model="query" type="search" :placeholder="`搜索${title}或参数集`" :disabled="disabled" />
      <span>{{ families.length }} 个算法</span>
    </label>
    <div class="algorithm-browser">
      <div class="algorithm-options" role="group" :aria-label="`${title}算法`">
        <button
          v-for="item in families"
          :key="item.name"
          type="button"
          :aria-label="item.name"
          :class="{ active: current?.name === item.name, unavailable: !item.variants.some(row => row.available) }"
          :aria-pressed="item.variants.some(row => selected.includes(row.value))"
          :disabled="disabled"
          @click="choose(item.name, item.variants)"
        >
          <span>{{ item.name }}</span>
          <span v-if="item.variants.some(row => row.uses_iccs)" class="lab-muted text-xs">ICCS</span>
          <span class="algorithm-state">
            {{
              item.variants.some(row => selected.includes(row.value))
                ? '✓'
                : item.variants.some(row => row.available)
                  ? '›'
                  : '不可用'
            }}
          </span>
        </button>
        <p v-if="!families.length" class="lab-muted p-3">未找到匹配算法</p>
      </div>
      <div v-if="current" class="algorithm-parameters" :aria-label="`${current.name}参数集`">
        <h4>{{ current.name }}</h4>
        <p class="lab-muted mb-3">{{ current.variants.length > 1 ? '选择参数集，可多选' : '选择算法' }}</p>
        <div v-for="item in current.variants" :key="item.value" class="parameter-row">
          <button
            type="button"
            :aria-pressed="selected.includes(item.value)"
            :disabled="disabled || !item.available"
            @click="toggle(item.value)"
          >
            <span>
              {{ current.variants.length > 1 ? item.parameter_set || item.label : item.family || item.label }}
            </span>
            <span>{{ selected.includes(item.value) ? '✓' : '+' }}</span>
          </button>
          <p v-if="!item.available" class="unavailable-reason">{{ item.reason || '暂无可用的 Reference C 实现' }}</p>
          <p v-else-if="item.runtime_issue" class="unavailable-reason">{{ item.runtime_issue }}；可选择重试</p>
          <span v-else-if="item.uses_iccs" class="lab-muted text-xs">ICCS 辅助函数 · 实验接入</span>
          <span v-else-if="item.collection === 'NGCC' && item.claimed_security_bits" class="lab-muted text-xs">
            官方声明 {{ item.claimed_security_bits }} bit
          </span>
          <span v-else-if="item.collection === 'NIST' && item.security_level" class="lab-muted text-xs">
            NIST 安全类别 {{ item.security_level }}
          </span>
        </div>
      </div>
    </div>
    <div class="algorithm-selected" :aria-label="`${title}已选算法`">
      <span v-if="!selected.length" class="lab-muted">请选择算法，可多选</span>
      <button
        v-for="value in selected"
        :key="value"
        type="button"
        :disabled="disabled"
        :aria-label="`移除 ${items.find(item => item.value === value)?.label ?? value}`"
        @click="toggle(value)"
      >
        {{ items.find(item => item.value === value)?.label ?? '旧配置，请移除重选' }}
        <span aria-hidden="true">×</span>
      </button>
    </div>
  </section>
</template>

<style scoped>
.algorithm-menu header {
  display: flex;
  align-items: start;
  justify-content: space-between;
  gap: 12px;
}
.algorithm-menu {
  container-type: inline-size;
}
.algorithm-menu h3 {
  font-size: 16px;
  font-weight: 600;
}
.algorithm-menu header p {
  margin-top: 6px;
}
.algorithm-categories {
  display: flex;
  gap: 6px;
  padding: 4px;
  margin: 20px 0 14px;
  background: color-mix(in srgb, var(--lab-primary) 5%, var(--lab-surface));
  border-radius: 9px;
}
.algorithm-categories button {
  flex: 1;
  padding: 8px 12px;
  border-radius: 6px;
  color: var(--lab-muted);
}
.algorithm-categories button[aria-pressed='true'] {
  background: var(--lab-surface);
  color: var(--lab-primary);
  box-shadow: 0 1px 4px #0001;
  font-weight: 600;
}
.algorithm-search {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  font-size: 12px;
  color: var(--lab-muted);
}
.algorithm-search input {
  min-width: 0;
  flex: 1;
  padding: 9px 12px;
  background: var(--lab-surface);
  border: 1px solid var(--lab-border);
  border-radius: 7px;
  color: var(--lab-text);
}
.algorithm-browser {
  display: grid;
  grid-template-columns: minmax(140px, 1fr) minmax(180px, 1.4fr);
  border: 1px solid var(--lab-border);
  border-radius: 8px;
  overflow: hidden;
}
.algorithm-options {
  max-height: 320px;
  min-height: 190px;
  overflow-y: auto;
  border-right: 1px solid var(--lab-border);
}
.algorithm-options button {
  display: flex;
  width: 100%;
  justify-content: space-between;
  gap: 12px;
  padding: 12px;
  text-align: left;
  border-bottom: 1px solid var(--lab-border);
}
.algorithm-options button.active {
  background: color-mix(in srgb, var(--lab-primary) 6%, var(--lab-surface));
  color: var(--lab-primary);
}
.algorithm-state {
  font-size: 12px;
  white-space: nowrap;
}
.algorithm-options .unavailable {
  color: var(--lab-muted);
}
.algorithm-parameters {
  padding: 14px;
  max-height: 320px;
  overflow-y: auto;
}
.algorithm-parameters h4 {
  font-weight: 600;
  margin-bottom: 6px;
}
.parameter-row {
  margin-bottom: 12px;
}
.parameter-row button {
  display: flex;
  width: 100%;
  justify-content: space-between;
  text-align: left;
  padding: 9px 10px;
  border: 1px solid var(--lab-border);
  border-radius: 6px;
  margin-bottom: 5px;
}
.parameter-row button[aria-pressed='true'] {
  border-color: var(--lab-primary);
  color: var(--lab-primary);
}
.unavailable-reason {
  color: var(--lab-muted);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.algorithm-selected {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
  min-height: 28px;
  font-size: 12px;
}
.algorithm-selected button {
  padding: 4px 9px;
  border-radius: 5px;
  background: color-mix(in srgb, var(--lab-primary) 7%, var(--lab-surface));
}
button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
button:focus-visible,
input:focus-visible {
  outline: 2px solid var(--lab-primary);
  outline-offset: 2px;
}
@container (max-width: 420px) {
  .algorithm-browser {
    grid-template-columns: minmax(0, 1fr);
  }
  .algorithm-options {
    min-height: 0;
    max-height: 200px;
    border-right: 0;
    border-bottom: 1px solid var(--lab-border);
  }
  .algorithm-parameters {
    padding: 10px;
  }
}
</style>
