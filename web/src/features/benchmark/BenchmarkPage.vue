<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import SettingsPage from './SettingsPage.vue';
import BenchmarkResults from './BenchmarkResults.vue';
import BusinessPage from './BusinessPage.vue';
import LabShell from './LabShell.vue';
import TlsWorkspaceShell from './TlsWorkspaceShell.vue';
import ExperimentProgress from './ExperimentProgress.vue';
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
const historyExpanded = ref(false);
const selectedGroup = computed(() => (store.group?.group_id === route.query.group_id ? store.group : null));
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
    if (props.page === 'tls') await store.initializeSettings();
    else store.initializeBusiness();
    return;
  }
  const id = route.query.group_id;
  store.activateReadOnly();
  if (id !== undefined) {
    if (typeof id === 'string' && uuid.test(id)) {
      if (!store.history.length) void store.loadHistory();
      if (!viewActive || route.path !== paths.results || route.query.group_id !== id) return;
      await store.openGroup(id);
    } else store.groupError = '实验组ID无效';
  } else {
    const location = route.fullPath;
    await store.loadHistory(1);
    if (!viewActive || route.fullPath !== location || store.groupError) return;
    const latest = store.history[0];
    if (latest) await router.replace({ path: paths.results, query: { group_id: latest.group_id } });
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
  historyExpanded.value = false;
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
  <SettingsPage v-if="step === 2" @back="router.push(destination('business'))" @submitted="open" />
  <TlsWorkspaceShell v-else :page="page">
    <LabShell class="page workspace-content">
      <BusinessPage
        v-if="step === 1"
        :format-payload="formatPayload"
        :prepare-dataset="prepareDataset"
        @confirmed="confirmBusiness"
      />
      <NAlert v-if="store.groupError" type="error" class="mb-4">{{ store.groupError }}</NAlert>
      <section v-if="step === 3" data-testid="pqc-results-explorer">
        <header class="page-heading">
          <div>
            <div class="eyebrow">EXPERIMENT RESULTS</div>
            <h1>实验结果</h1>
            <p>查看实验进度、比较 TLS 性能与逐轮数据。</p>
          </div>
          <NSpace>
            <NButton type="primary" :disabled="store.starting" @click="newExperiment">新建实验</NButton>
            <NButton v-if="selectedGroup" @click="reuse">复用本组配置</NButton>
            <NButton
              :aria-expanded="historyExpanded"
              aria-controls="pqc-experiment-history"
              @click="historyExpanded = !historyExpanded"
            >
              实验历史
            </NButton>
          </NSpace>
        </header>
        <div class="lab-results-layout" :class="{ 'lab-results-with-history': historyExpanded }">
          <div class="min-w-0">
            <template v-if="selectedGroup">
              <dl
                v-if="terminal.has(selectedGroup.status)"
                class="lab-panel lab-stats"
                data-testid="pqc-result-summary"
                aria-label="实验结果汇总"
              >
                <div>
                  <dt>实验组合</dt>
                  <dd>{{ selectedGroup.cases.length }}</dd>
                </div>
                <div>
                  <dt>
                    {{
                      selectedGroup.config.method === 'tls-business-cycle-v1'
                        ? '完整 / 计划业务周期'
                        : '成功 / 计划调用'
                    }}
                  </dt>
                  <dd>
                    {{ selectedGroup.summary.success }}
                    <small class="lab-muted text-sm">/ {{ selectedGroup.summary.planned_repeats }}</small>
                  </dd>
                </div>
                <div>
                  <dt>
                    {{ selectedGroup.config.method === 'tls-business-cycle-v1' ? '失败 / 部分周期' : '失败 / 超时' }}
                  </dt>
                  <dd>
                    {{ selectedGroup.summary.failed }}
                    <small class="lab-muted text-sm">
                      /
                      {{
                        selectedGroup.config.method === 'tls-business-cycle-v1'
                          ? (selectedGroup.summary.partial ?? 0)
                          : selectedGroup.summary.timeout
                      }}
                    </small>
                  </dd>
                </div>
                <div>
                  <dt>
                    {{ selectedGroup.config.method === 'tls-business-cycle-v1' ? '已确认业务项' : confirmationLabel }}
                  </dt>
                  <dd>{{ selectedGroup.summary.confirmed_count }}</dd>
                </div>
              </dl>
              <ExperimentProgress v-else :progress="selectedGroup.progress" :status="selectedGroup.status" />
              <NAlert v-if="selectedGroup.error" type="error" class="mb-4">
                {{ selectedGroup.error.error_code }} · {{ selectedGroup.error.message }}
              </NAlert>
              <BenchmarkResults :confirmation-label="confirmationLabel">
                <template #group-status>
                  <div class="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-x-3 gap-y-1">
                    <span class="lab-muted break-all">实验组 {{ selectedGroup.group_id }}</span>
                    <NTag
                      size="small"
                      :type="
                        selectedGroup.status === 'completed'
                          ? 'success'
                          : terminal.has(selectedGroup.status)
                            ? 'warning'
                            : 'info'
                      "
                    >
                      {{ statusLabels[selectedGroup.status] ?? selectedGroup.status }}
                    </NTag>
                    <NButton v-if="!terminal.has(selectedGroup.status)" size="small" @click="store.cancelGroup">
                      取消实验
                    </NButton>
                  </div>
                </template>
              </BenchmarkResults>
            </template>
            <section v-else-if="!store.groupError" class="lab-panel">
              <NEmpty
                v-if="!route.query.group_id && !store.historyLoading && !store.historyTotal"
                description="暂无实验记录，点击新建实验开始"
              />
              <p v-else class="lab-muted" role="status">正在读取实验结果…</p>
            </section>
          </div>
          <aside id="pqc-experiment-history" :hidden="!historyExpanded" class="lab-panel lab-history-panel">
            <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
              <h3 class="font-medium">实验历史</h3>
              <NButton size="small" :loading="store.historyLoading" @click="store.loadHistory()">刷新历史</NButton>
            </div>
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
        </div>
      </section>
    </LabShell>
  </TlsWorkspaceShell>
</template>
