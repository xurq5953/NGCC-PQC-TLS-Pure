<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router';
import { useI18n } from 'vue-i18n';
import type { Uuid } from '@/service/pqc/generated/contracts';
import definitions from '@/service/pqc/generated/defs.json';
import { usePqcRunStore } from '@/service/pqc/store';
import type { RunView, StartSelection } from '@/service/pqc/types';
import WorkbenchPanel from './modules/workbench-panel.vue';
import ExperimentSettings from './modules/experiment-settings.vue';
import ExperimentResults from '../dashboard/modules/experiment-results.vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import { labMessages } from './modules/lab-copy';

defineOptions({ name: 'PqcPaymentWorkbench' });

const route = useRoute();
const router = useRouter();
const { locale, t } = useI18n({ useScope: 'local', messages: labMessages });
const store = usePqcRunStore();
const experiments = usePqcExperimentStore();
const UUID_PATTERN = new RegExp(definitions.$defs.uuid.pattern);
const routeError = ref<string | null>(null);
const viewActive = ref(false);
type LabPage = 'settings' | 'results' | 'details';
const props = withDefaults(defineProps<{ defaultPage?: LabPage }>(), { defaultPage: 'settings' });
const pages: LabPage[] = ['settings', 'results', 'details'];
const activePage = computed<LabPage>(() => {
  const value = route.query.view;
  if (typeof value === 'string' && pages.includes(value as LabPage)) return value as LabPage;
  if (route.query.run_id !== undefined || route.query.dataset_id !== undefined) return 'details';
  return route.query.experiment_id !== undefined ? 'results' : props.defaultPage;
});
const experimentRouteError = computed(() =>
  route.query.experiment_id !== undefined && !parseRouteRunId(route.query.experiment_id) ? t('invalidExperiment') : null
);

function changeView(page: LabPage): void {
  if (page !== activePage.value) void router.push({ query: { ...route.query, view: page } });
}

function handleTabKey(event: KeyboardEvent, index: number): void {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  event.preventDefault();
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? 2 : (index + (event.key === 'ArrowRight' ? 1 : 2)) % 3;
  changeView(pages[next]!);
  (event.currentTarget as HTMLElement).parentElement
    ?.querySelector<HTMLButtonElement>(`[data-page="${pages[next]}"]`)
    ?.focus();
}

function previewDataset(id: string): void {
  void router.push({ query: { ...route.query, view: 'details', dataset_id: id, run_id: undefined } });
}

function restoreDataset(): void {
  if (!viewActive.value || route.query.run_id !== undefined) return;
  const id = parseRouteRunId(route.query.dataset_id);
  if (id) void store.loadDataset(id);
}
watch(() => [route.query.dataset_id, route.query.run_id], restoreDataset);

function restoreExperiment(): void {
  if (!viewActive.value) return;
  const id = route.query.experiment_id;
  if (typeof id === 'string' && UUID_PATTERN.test(id)) void experiments.openGroup(id);
  else if (id === undefined && experiments.selectedExperimentId) void experiments.refreshGroup();
}
watch(() => route.query.experiment_id, restoreExperiment);

function openGroup(id: string): void {
  if (route.query.experiment_id === id) void experiments.openGroup(id);
  void router.push({ query: { view: 'results', experiment_id: id } });
}
async function openChild(id: string): Promise<void> {
  const groupId = experiments.selectedExperimentId;
  if (groupId) {
    // Verify membership before using the old Run detail endpoint, including URL restores.
    const found = await experiments.isChild(groupId, id);
    if (!found || groupId !== experiments.selectedExperimentId) {
      routeError.value = '子 Run 不属于当前实验组';
      return;
    }
  }
  experiments.selectedChildRunId = id;
  await router.push({ query: { view: 'details', ...(groupId ? { experiment_id: groupId } : {}), run_id: id } });
}

function parseRouteRunId(value: unknown): Uuid | null {
  if (typeof value !== 'string' || !UUID_PATTERN.test(value)) return null;
  return value as Uuid;
}

const routeRunId = computed(() => parseRouteRunId(route.query.run_id));
const routeHasRunQuery = computed(() => route.query.run_id !== undefined);
const routeDatasetId = computed(() => parseRouteRunId(route.query.dataset_id));
const datasetRouteError = computed(() =>
  !routeHasRunQuery.value && route.query.dataset_id !== undefined && !routeDatasetId.value ? t('invalidDataset') : null
);

const restoreLoading = ref(false);
const refreshing = ref(false);
const localStartedRunId = ref<Uuid | null>(null);
const restoreGeneration = ref(0);

const selectedRunId = computed<Uuid | null>(() => {
  if (routeHasRunQuery.value) return routeRunId.value;
  if (route.query.dataset_id !== undefined) return null;
  if (route.query.experiment_id !== undefined) return null;
  return store.selectedRunId;
});

const currentRunView = computed<RunView | null>(() => {
  if (routeError.value) return null;
  const runView = store.runView;
  if (!runView || selectedRunId.value !== runView.summary.run_id) return null;
  return runView;
});

// A failed or delayed URL restore must never expose a previously selected batch.
const panelDataset = computed(() => {
  const dataset = store.dataset;
  if (routeHasRunQuery.value || selectedRunId.value) {
    const run = currentRunView.value?.summary;
    return run && dataset?.dataset_id === run.dataset_id && dataset.dataset_digest === run.dataset_digest
      ? dataset
      : null;
  }
  if (route.query.dataset_id !== undefined) {
    return routeDatasetId.value && dataset?.dataset_id === routeDatasetId.value ? dataset : null;
  }
  return route.query.experiment_id !== undefined ? null : dataset;
});

const runMatchesDataset = computed(() => {
  const dataset = panelDataset.value;
  const run = currentRunView.value?.summary;
  return (
    dataset?.state === 'FROZEN' &&
    dataset.dataset_digest !== null &&
    run !== undefined &&
    run.dataset_id === dataset.dataset_id &&
    run.dataset_digest === dataset.dataset_digest
  );
});

const datasetPage = computed(() => store.datasetItemsPage);
const datasetItemsReady = computed(() => {
  const page = datasetPage.value;
  return panelDataset.value !== null && page !== null && page.page === store.datasetPageNumber && page.page_size === 50;
});

const runItemsReady = computed(() => {
  const page = store.runItemsPage;
  const run = currentRunView.value;
  return (
    run !== null &&
    page !== null &&
    page.run_id === run.summary.run_id &&
    page.page === store.datasetPageNumber &&
    page.page_size === 50 &&
    store.runPageNumber === store.datasetPageNumber
  );
});

const itemsReady = computed(() => datasetItemsReady.value && (!runMatchesDataset.value || runItemsReady.value));
const datasetPayments = computed(() => (datasetItemsReady.value ? (datasetPage.value?.items ?? []) : []));
const datasetTotal = computed(() => (datasetItemsReady.value ? (datasetPage.value?.total ?? null) : null));
const datasetPageNumber = computed(() => store.datasetPageNumber);

const panelRunView = computed<RunView | null>(() => {
  const view = currentRunView.value;
  if (!view) return null;
  if (runMatchesDataset.value && !runItemsReady.value) return { ...view, items: [] };
  return view;
});

const busy = computed(() => store.busy || restoreLoading.value);
const panelError = computed(() => datasetRouteError.value ?? routeError.value ?? store.error);

async function restoreRun(runId: Uuid): Promise<void> {
  if (!viewActive.value) return;
  const generation = ++restoreGeneration.value;
  restoreLoading.value = true;
  routeError.value = null;
  if (route.query.experiment_id !== undefined) {
    const id = parseRouteRunId(route.query.experiment_id);
    try {
      if (!id || !(await experiments.isChild(id, runId))) {
        if (generation === restoreGeneration.value) {
          routeError.value = '子 Run 不属于当前实验组或尚未物化';
          restoreLoading.value = false;
        }
        return;
      }
    } catch {
      if (generation === restoreGeneration.value) {
        routeError.value = '无法验证实验组与子 Run 关联';
        restoreLoading.value = false;
      }
      return;
    }
    if (!viewActive.value || generation !== restoreGeneration.value) return;
  }
  await store.openRunFromUrl(runId, true);
  if (generation === restoreGeneration.value && viewActive.value && selectedRunId.value === runId) {
    restoreLoading.value = false;
  }
}

function reconcileRouteRun(): void {
  if (!viewActive.value) return;
  if (routeHasRunQuery.value) {
    const runId = routeRunId.value;
    if (!runId) {
      store.releaseView();
      restoreGeneration.value += 1;
      restoreLoading.value = false;
      routeError.value = 'run_id 必须是小写规范 UUID；未读取该 Run。';
      return;
    }
    if (!store.capabilities) void store.loadCapabilities();
    if (localStartedRunId.value === runId) {
      localStartedRunId.value = null;
      restoreGeneration.value += 1;
      restoreLoading.value = false;
      routeError.value = null;
      return;
    }
    void restoreRun(runId);
    return;
  }

  routeError.value = null;
  const runId = selectedRunId.value;
  if (runId) void restoreRun(runId);
  else {
    restoreGeneration.value += 1;
    restoreLoading.value = false;
  }
}

watch(() => [route.query.run_id, route.query.experiment_id], reconcileRouteRun);

function activateView(): void {
  if (viewActive.value) return;
  viewActive.value = true;
  void experiments.loadOptions();
  void experiments.loadDatasets();
  void experiments.loadHistory();
  restoreExperiment();
  restoreDataset();
  void store.loadCapabilities();
  reconcileRouteRun();
  void store.refreshRecentRuns();
}

function releaseView(): void {
  if (!viewActive.value) return;
  viewActive.value = false;
  restoreGeneration.value += 1;
  restoreLoading.value = false;
  store.releaseView();
  experiments.release();
}

onMounted(activateView);
onActivated(activateView);
onBeforeRouteLeave(releaseView);
onDeactivated(releaseView);
onBeforeUnmount(releaseView);

async function generateDataset(count: number, seed: number): Promise<void> {
  await store.generateNewDataset(count, seed);
}

async function freezeDataset(): Promise<void> {
  await store.freezeCurrentDataset();
}

async function startRun(selection: StartSelection): Promise<void> {
  if (busy.value) return;
  const created = await store.startSelectedRun(selection);
  if (!created || !viewActive.value) return;

  // The POST already selected this Run. Mark it before changing the URL so its
  // watcher does not open a second scope or replay any mutation.
  localStartedRunId.value = created.run_id;
  restoreGeneration.value += 1;
  restoreLoading.value = false;
  routeError.value = null;
  await router.replace({ query: { ...route.query, run_id: created.run_id } });
}

async function cancelRun(runId: string): Promise<void> {
  const exactRunId = parseRouteRunId(runId);
  if (exactRunId && selectedRunId.value === exactRunId) await store.cancelSelectedRun(exactRunId);
}

async function changePage(page: number): Promise<void> {
  if (!panelDataset.value) return;
  const target = Math.max(1, Math.trunc(page));
  const sameRunAndDataset = runMatchesDataset.value;
  const pageTasks: Promise<void>[] = [store.setDatasetPage(target)];
  if (sameRunAndDataset) pageTasks.push(store.setRunPage(target));
  await Promise.all(pageTasks);
}

async function refreshView(): Promise<void> {
  if (refreshing.value) return;
  refreshing.value = true;
  try {
    if (!routeHasRunQuery.value && routeDatasetId.value) await store.loadDataset(routeDatasetId.value);
    else if (selectedRunId.value) await store.refreshCurrentView();
  } finally {
    refreshing.value = false;
  }
}
</script>

<template>
  <main class="pqc-lab" data-testid="pqc-lab">
    <header class="lab-header">
      <div class="lab-brand">
        <span class="lab-symbol" aria-hidden="true">
          <span />
          <span />
          <span />
        </span>
        <div>
          <div class="lab-eyebrow">NGCC · PQC / TLS</div>
          <h1>{{ t('title') }}</h1>
        </div>
      </div>
      <p class="lab-description">{{ t('description') }}</p>
      <span class="lab-protocol">TLS 1.3</span>
    </header>
    <nav class="lab-tabs" role="tablist" :aria-label="t('navigation')">
      <button
        v-for="(page, index) in pages"
        :id="`lab-tab-${page}`"
        :key="page"
        type="button"
        role="tab"
        :data-page="page"
        :data-testid="`pqc-tab-${page}`"
        :aria-selected="activePage === page"
        :aria-controls="`lab-panel-${page}`"
        :tabindex="activePage === page ? 0 : -1"
        :class="{ active: activePage === page }"
        @click="changeView(page)"
        @keydown="handleTabKey($event, index)"
      >
        <span class="tab-number">0{{ index + 1 }}</span>
        {{ t(page) }}
        <span v-if="page === 'results' && experiments.group" class="tab-count">{{ experiments.group.case_count }}</span>
      </button>
      <span class="lab-tabs-note">{{ t('flow') }}</span>
    </nav>
    <section
      :id="`lab-panel-${activePage}`"
      class="lab-content"
      role="tabpanel"
      :aria-labelledby="`lab-tab-${activePage}`"
    >
      <ExperimentSettings v-if="activePage === 'settings'" @preview-dataset="previewDataset" @submitted="openGroup" />
      <template v-else-if="activePage === 'results'">
        <NAlert v-if="experimentRouteError" type="error">{{ experimentRouteError }}</NAlert>
        <ExperimentResults
          v-else
          @open-group="openGroup"
          @open-run="openChild"
          @reuse="changeView('settings')"
          @create="changeView('settings')"
        />
      </template>
      <WorkbenchPanel
        v-else
        :locale="locale"
        :dataset="panelDataset"
        :payments="datasetPayments"
        :total="datasetTotal"
        :page="datasetPageNumber"
        :items-ready="itemsReady"
        :capabilities="store.capabilities?.algorithms ?? []"
        :profiles="store.capabilities?.tls_profiles ?? []"
        :run-view="panelRunView"
        :busy="busy"
        :refreshing="refreshing"
        :run-loading="restoreLoading"
        :error="panelError"
        :demo-available="store.demoAvailable"
        :capability-loading="store.capabilitiesLoading"
        @generate="generateDataset"
        @freeze="freezeDataset"
        @start="startRun"
        @cancel="cancelRun"
        @page="changePage"
        @refresh="refreshView"
        @configure="changeView('settings')"
        @results="changeView('results')"
      />
    </section>
  </main>
</template>

<style scoped>
.pqc-lab {
  min-width: 0;
  color: var(--text-color, #172b4d);
  background: var(--body-color, #f3f6fb);
}
.lab-header {
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 24px 28px;
  border: 1px solid var(--divider-color, #e3eaf2);
  border-bottom: 0;
  border-radius: 12px 12px 0 0;
  background: var(--card-color, #fff);
}
.lab-brand {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 12px;
}
.lab-symbol {
  display: flex;
  align-items: end;
  gap: 4px;
  width: 35px;
  height: 34px;
}
.lab-symbol span {
  width: 7px;
  border-radius: 3px;
  background: #2455db;
}
.lab-symbol span:nth-child(1) {
  height: 17px;
  opacity: 0.5;
}
.lab-symbol span:nth-child(2) {
  height: 28px;
}
.lab-symbol span:nth-child(3) {
  height: 22px;
  opacity: 0.75;
}
.lab-eyebrow {
  margin-bottom: 4px;
  color: var(--text-color-3, #718096);
  font-size: 10px;
  font-weight: 650;
  letter-spacing: 0.15em;
}
.lab-header h1 {
  margin: 0;
  font-size: 21px;
  font-weight: 650;
  letter-spacing: -0.03em;
}
.lab-description {
  flex: 1;
  margin: 18px 0 0;
  color: var(--text-color-3, #718096);
  font-size: 12px;
}
.lab-protocol {
  padding: 5px 9px;
  border: 1px solid var(--divider-color, #e3eaf2);
  border-radius: 5px;
  color: var(--text-color-2, #57677f);
  font:
    11px ui-monospace,
    monospace;
  white-space: nowrap;
}
.lab-tabs {
  display: flex;
  align-items: stretch;
  gap: 24px;
  padding: 0 28px;
  border: 1px solid var(--divider-color, #e3eaf2);
  background: var(--card-color, #fff);
}
.lab-tabs button {
  position: relative;
  display: flex;
  min-height: 54px;
  align-items: center;
  gap: 8px;
  padding: 0 2px;
  border: 0;
  background: transparent;
  color: var(--text-color-3, #718096);
  font-size: 13px;
  font-weight: 550;
  cursor: pointer;
  white-space: nowrap;
}
.lab-tabs button:hover,
.lab-tabs button.active {
  color: #2455db;
}
.lab-tabs button.active::after {
  position: absolute;
  right: 0;
  bottom: -1px;
  left: 0;
  height: 3px;
  border-radius: 3px 3px 0 0;
  background: #2455db;
  content: '';
}
.lab-tabs button:focus-visible {
  outline: 2px solid #2455db;
  outline-offset: 4px;
}
.tab-number {
  opacity: 0.65;
  font:
    10px ui-monospace,
    monospace;
}
.tab-count {
  padding: 1px 6px;
  border-radius: 4px;
  background: rgb(36 85 219 / 8%);
  font-size: 10px;
}
.lab-tabs-note {
  align-self: center;
  margin-left: auto;
  color: var(--text-color-3, #718096);
  font-size: 11px;
}
.lab-content {
  padding: 24px 0 0;
}
@media (max-width: 960px) {
  .lab-description,
  .lab-tabs-note {
    display: none;
  }
  .lab-header {
    justify-content: space-between;
  }
}
@media (max-width: 600px) {
  .lab-header {
    padding: 18px 16px;
  }
  .lab-tabs {
    gap: 18px;
    padding: 0 16px;
  }
  .lab-header h1 {
    font-size: 18px;
  }
  .lab-tabs button {
    font-size: 12px;
  }
  .lab-content {
    padding-top: 16px;
  }
  .tab-number {
    display: none;
  }
}
</style>
