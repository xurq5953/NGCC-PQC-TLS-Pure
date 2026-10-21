<script setup lang="ts">
import { onActivated, onBeforeUnmount, onDeactivated, onMounted, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import SettingsPage from './SettingsPage.vue';
import BenchmarkResults from './BenchmarkResults.vue';
import LabShell from './LabShell.vue';
const store = usePqcExperimentStore();
withDefaults(defineProps<{ formatPayload?: (value: string) => string; confirmationLabel?: string }>(), {
  confirmationLabel: '已确认消息',
  formatPayload: undefined
});
const route = useRoute();
const router = useRouter();
const terminal = new Set(['completed', 'completed_with_failures', 'failed', 'cancelled', 'interrupted']);
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
async function restore(): Promise<void> {
  const id = route.query.group_id;
  if (id !== undefined) {
    store.activateReadOnly();
    if (typeof id === 'string' && uuid.test(id)) await store.openGroup(id);
    else store.groupError = '实验组ID无效';
  } else if (route.query.view === 'history') {
    store.activateReadOnly();
    await store.loadHistory();
  } else await store.initializeSettings();
}
async function open(id: string): Promise<void> {
  await router.replace({ query: { group_id: id } });
}
let viewActive = false;
function activate(): void {
  if (!viewActive) {
    viewActive = true;
    void restore();
  }
}
function release(): void {
  viewActive = false;
  store.release();
}
onMounted(activate);
onActivated(activate);
onDeactivated(release);
watch(
  () => route.fullPath,
  () => {
    if (viewActive) void restore();
  }
);
onBeforeUnmount(release);
</script>

<template>
  <LabShell title="PQC 实验工作台" description="配置实验组合、比较实际观测、查看运行证据">
    <template #navigation>
      <NSpace>
        <NButton @click="router.replace({ query: {} })">新建实验</NButton>
        <NButton @click="router.replace({ query: { view: 'history' } })">实验历史</NButton>
      </NSpace>
    </template>
    <SettingsPage
      v-if="!route.query.group_id && route.query.view !== 'history'"
      :format-payload="formatPayload"
      @submitted="open"
    />
    <NAlert v-if="store.groupError" type="error" class="mb-4">{{ store.groupError }}</NAlert>
    <NCard v-if="route.query.view === 'history'" title="实验历史">
      <div v-for="item in store.history" :key="item.group_id" class="mb-3">
        <NButton text @click="open(item.group_id)">
          {{ item.created_at }} · {{ item.case_count }}组合 · {{ item.planned_repeats }}轮 · {{ item.status }}
        </NButton>
      </div>
      <NEmpty v-if="!store.history.length" description="暂无通用实验" />
      <NPagination
        :page="store.historyPage"
        :page-size="20"
        :item-count="store.historyTotal"
        @update:page="store.loadHistory"
      />
    </NCard>
    <template v-if="route.query.group_id && store.group?.group_id === route.query.group_id">
      <NCard title="完整链路结果" class="mb-4">
        <p class="mb-2 break-all">{{ store.group.group_id }} · {{ store.group.status }}</p>
        <p class="mb-2">
          {{ store.group.config.dataset.display_name }} · {{ store.group.config.dataset.item_count }}条 ·
          {{ store.group.config.dataset.raw_bytes }} B原始数据
        </p>
        <p class="mb-2">{{ store.group.config.method }} · {{ store.group.config.draft.repetitions }}轮/组合</p>
        <p class="mb-3">
          {{ confirmationLabel }} {{ store.group.summary.confirmed_count }} · 计划{{
            store.group.summary.planned_repeats
          }}轮 / 已开始{{ store.group.summary.started_repeats }}轮 / 未执行{{ store.group.summary.not_run }}轮
        </p>
        <NAlert v-if="store.group.error" type="error">
          {{ store.group.error.error_code }} · {{ store.group.error.message }}
        </NAlert>
        <NButton v-if="!terminal.has(store.group.status)" @click="store.cancelGroup">取消实验</NButton>
      </NCard>
      <BenchmarkResults :confirmation-label="confirmationLabel" />
    </template>
  </LabShell>
</template>
