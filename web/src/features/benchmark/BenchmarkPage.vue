<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, watch } from 'vue';
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import SettingsPage from './SettingsPage.vue';
import BenchmarkResults from './BenchmarkResults.vue';
import BusinessPage from './BusinessPage.vue';
import LabShell from './LabShell.vue';
const store = usePqcExperimentStore();
const props = withDefaults(
  defineProps<{
    page: 'business' | 'tls' | 'results';
    formatPayload?: (value: string) => string;
    confirmationLabel?: string;
    prepareDataset?: () => Promise<boolean>;
  }>(),
  {
    confirmationLabel: '已确认消息',
    formatPayload: undefined,
    prepareDataset: undefined
  }
);
const route = useRoute();
const router = useRouter();
let viewActive = false;
const paymentEnabled = import.meta.env.VITE_PQC_PAYMENT_ENABLED !== 'false';
const paths = {
  business: paymentEnabled ? '/pqc/payment/workbench' : '/pqc/benchmark',
  tls: '/pqc/benchmark',
  results: '/pqc/dashboard/cockpit'
};
function destination(page: 'business' | 'tls' | 'results') {
  return { path: paths[page], query: !paymentEnabled && page !== 'results' ? { step: page } : {} };
}
const step = computed(() => ({ business: 1, tls: 2, results: 3 })[props.page]);
async function confirmBusiness(): Promise<void> {
  store.businessConfirmed = true;
  await router.push(destination('tls'));
}
async function newExperiment(): Promise<void> {
  store.businessConfirmed = false;
  store.selectDataset(null);
  await router.push(destination('business'));
}
async function reuse(): Promise<void> {
  store.reuseGroup();
  await router.push(destination('business'));
}
const terminal = new Set(['completed', 'completed_with_failures', 'failed', 'cancelled', 'interrupted']);
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const statusLabels: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  completed: '已完成',
  completed_with_failures: '已完成（部分失败）',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断'
};
async function restore(): Promise<void> {
  if (route.path !== paths[props.page]) return;
  if (
    props.page !== 'results' &&
    (route.query.group_id ||
      route.query.view === 'history' ||
      route.query.experiment_id ||
      route.query.run_id ||
      route.query.dataset_id ||
      route.query.view === 'legacy')
  ) {
    await router.replace({ path: paths.results, query: route.query });
    return;
  }
  if (props.page !== 'results') {
    store.groupError = null;
    await store.initializeSettings();
    return;
  }
  const id = route.query.group_id;
  store.activateReadOnly();
  if (id !== undefined) {
    if (typeof id === 'string' && uuid.test(id)) {
      if (!store.history.length) await store.loadHistory();
      if (!viewActive || route.path !== paths.results || route.query.group_id !== id) return;
      await store.openGroup(id);
    } else store.groupError = '实验组ID无效';
  } else {
    await store.loadHistory();
  }
}
async function open(id: string): Promise<void> {
  await router.push({ path: paths.results, query: { group_id: id } });
}
function activate(): void {
  if (!viewActive) {
    viewActive = true;
    void restore();
  }
}
function release(): void {
  if (!viewActive) return;
  viewActive = false;
  store.release();
}
onBeforeRouteLeave(release);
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
  <LabShell>
    <BusinessPage
      v-if="step === 1"
      :format-payload="formatPayload"
      :prepare-dataset="prepareDataset"
      @confirmed="confirmBusiness"
    />
    <SettingsPage
      v-if="step === 2 && store.businessConfirmed"
      @back="router.push(destination('business'))"
      @submitted="open"
    />
    <NCard v-else-if="step === 2" title="TLS 设置">
      <p class="mb-4">请先确认调用次数和测试数据。</p>
      <NButton type="primary" @click="router.push(destination('business'))">
        {{ paymentEnabled ? '前往模拟付款工作台' : '前往业务数据设置' }}
      </NButton>
    </NCard>
    <NAlert v-if="store.groupError" type="error" class="mb-4">{{ store.groupError }}</NAlert>
    <section v-if="step === 3" data-testid="pqc-results-explorer">
      <header class="lab-page-heading">
        <div>
          <h2>实验结果</h2>
          <p>选择实验组，对比各组合指标或查看调用明细。</p>
        </div>
        <NSpace>
          <NButton :loading="store.historyLoading" @click="store.loadHistory()">刷新历史</NButton>
          <NButton type="primary" :disabled="store.starting" @click="newExperiment">新建实验</NButton>
        </NSpace>
      </header>
      <div class="lab-results-layout">
        <aside class="lab-panel">
          <h3 class="mb-4 font-medium">实验历史</h3>
          <NSpin :show="store.historyLoading">
            <button
              v-for="item in store.history"
              :key="item.group_id"
              type="button"
              class="lab-history-item"
              :class="{ active: route.query.group_id === item.group_id }"
              :aria-current="route.query.group_id === item.group_id ? 'true' : undefined"
              @click="open(item.group_id)"
            >
              <time :datetime="item.created_at">
                {{ new Date(item.created_at).toLocaleString('zh-CN', { hour12: false }) }}
              </time>
              <small>{{ item.case_count }} 个组合 · {{ statusLabels[item.status] ?? item.status }}</small>
              <small>{{ item.group_id.slice(0, 8) }} · {{ item.planned_repeats }} 次调用</small>
            </button>
          </NSpin>
          <p class="lab-muted my-3">共 {{ store.historyTotal }} 个实验组</p>
          <NPagination
            simple
            :page="store.historyPage"
            :page-size="20"
            :item-count="store.historyTotal"
            :disabled="store.historyLoading"
            @update:page="store.loadHistory"
          />
        </aside>
        <div class="min-w-0">
          <template v-if="route.query.group_id && store.group?.group_id === route.query.group_id">
            <div class="lab-toolbar">
              <NButton size="small" @click="reuse">复用本组配置</NButton>
              <span class="lab-muted break-all">实验组 {{ store.group.group_id }}</span>
              <NTag
                :type="
                  store.group.status === 'completed' ? 'success' : terminal.has(store.group.status) ? 'warning' : 'info'
                "
              >
                {{ statusLabels[store.group.status] ?? store.group.status }}
              </NTag>
              <NButton v-if="!terminal.has(store.group.status)" size="small" @click="store.cancelGroup">
                取消实验
              </NButton>
            </div>
            <dl class="lab-panel lab-stats">
              <div>
                <dt>实验组合</dt>
                <dd>{{ store.group.cases.length }}</dd>
              </div>
              <div>
                <dt>成功 / 计划调用</dt>
                <dd>
                  {{ store.group.summary.success }}
                  <small class="lab-muted text-sm">/ {{ store.group.summary.planned_repeats }}</small>
                </dd>
              </div>
              <div>
                <dt>失败 / 超时</dt>
                <dd>
                  {{ store.group.summary.failed }}
                  <small class="lab-muted text-sm">/ {{ store.group.summary.timeout }}</small>
                </dd>
              </div>
              <div>
                <dt>{{ confirmationLabel }}</dt>
                <dd>{{ store.group.summary.confirmed_count }}</dd>
              </div>
            </dl>
            <p class="lab-muted mb-4">
              {{ store.group.config.dataset.display_name }} · {{ store.group.config.dataset.item_count }} 条 / 请求 ·
              {{ store.group.config.draft.repetitions }} 轮 / 组合 · {{ store.group.config.method }} · 已开始
              {{ store.group.summary.started_repeats }} 轮 / 未执行 {{ store.group.summary.not_run }} 轮
            </p>
            <NAlert v-if="store.group.error" type="error" class="mb-4">
              {{ store.group.error.error_code }} · {{ store.group.error.message }}
            </NAlert>
            <BenchmarkResults :confirmation-label="confirmationLabel" />
          </template>
          <section v-else class="lab-panel">
            <NEmpty
              :description="
                route.query.group_id
                  ? '正在读取实验；若读取失败，请查看上方提示'
                  : store.historyTotal
                    ? '从左侧选择实验，查看指标对比与运行明细'
                    : '暂无实验记录，点击新建实验开始'
              "
            />
          </section>
        </div>
      </div>
    </section>
  </LabShell>
</template>
