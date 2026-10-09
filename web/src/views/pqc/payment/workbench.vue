<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router';
import type { Uuid } from '@/service/pqc/generated/contracts';
import definitions from '@/service/pqc/generated/defs.json';
import { usePqcRunStore } from '@/service/pqc/store';
import type { RunView, StartSelection } from '@/service/pqc/types';
import WorkbenchPanel from './modules/workbench-panel.vue';

defineOptions({ name: 'PqcPaymentWorkbench' });

const route = useRoute();
const router = useRouter();
const store = usePqcRunStore();

const UUID_PATTERN = new RegExp(definitions.$defs.uuid.pattern);

function parseRouteRunId(value: unknown): Uuid | null {
  if (typeof value !== 'string' || !UUID_PATTERN.test(value)) return null;
  return value as Uuid;
}

const routeRunId = computed(() => parseRouteRunId(route.query.run_id));
const routeHasRunQuery = computed(() => route.query.run_id !== undefined);
const routeError = ref<string | null>(null);
const restoreLoading = ref(false);
const refreshing = ref(false);
const viewActive = ref(false);
const localStartedRunId = ref<Uuid | null>(null);
const restoreGeneration = ref(0);

const selectedRunId = computed<Uuid | null>(() => {
  if (routeHasRunQuery.value) return routeRunId.value;
  return store.selectedRunId;
});

const currentRunView = computed<RunView | null>(() => {
  const runView = store.runView;
  if (!runView || selectedRunId.value !== runView.summary.run_id) return null;
  return runView;
});

const runMatchesDataset = computed(() => {
  const dataset = store.dataset;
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
  return store.dataset !== null && page !== null && page.page === store.datasetPageNumber && page.page_size === 50;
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
const panelError = computed(() => routeError.value ?? store.error);

async function restoreRun(runId: Uuid): Promise<void> {
  if (!viewActive.value) return;
  const generation = ++restoreGeneration.value;
  restoreLoading.value = true;
  routeError.value = null;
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
  const runId = store.selectedRunId;
  if (runId) void restoreRun(runId);
  else {
    restoreGeneration.value += 1;
    restoreLoading.value = false;
  }
}

watch(() => route.query.run_id, reconcileRouteRun);

function activateView(): void {
  if (viewActive.value) return;
  viewActive.value = true;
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
    await store.refreshCurrentView();
  } finally {
    refreshing.value = false;
  }
}
</script>

<template>
  <WorkbenchPanel
    :dataset="store.dataset"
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
  />
</template>
