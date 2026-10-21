<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router';
import type { Uuid } from '@/service/pqc/generated/contracts';
import definitions from '@/service/pqc/generated/defs.json';
import { usePqcRunStore } from '@/service/pqc/store';
import CockpitPanel from './modules/cockpit-panel.vue';
import { usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';

defineOptions({ name: 'PqcCockpitRoute' });

const store = usePqcRunStore();
const experiments = usePqcExperimentStore();
const route = useRoute();
const router = useRouter();
const UUID_PATTERN = new RegExp(definitions.$defs.uuid.pattern);
const viewActive = ref(false);
const routeError = ref<string | null>(null);

function parseRunId(value: unknown): Uuid | null {
  return typeof value === 'string' && UUID_PATTERN.test(value) ? value : null;
}

const visibleRunView = computed(() => {
  if (routeError.value || (route.query.experiment_id !== undefined && route.query.run_id === undefined)) return null;
  if (route.query.run_id === undefined) return store.runView;
  const id = parseRunId(route.query.run_id);
  return id && store.runView?.summary.run_id === id ? store.runView : null;
});

function restoreRouteRun(): void {
  if (!viewActive.value) return;
  const value = route.query.run_id;
  const runId =
    value === undefined ? (route.query.experiment_id === undefined ? store.selectedRunId : null) : parseRunId(value);
  routeError.value = value !== undefined && !runId ? 'run_id 必须符合协议的规范 UUID；未读取该 Run。' : null;
  if (routeError.value) store.releaseView();
  else if (!store.capabilities) void store.loadCapabilities();
  if (runId) {
    const groupId = route.query.experiment_id;
    if (groupId === undefined) void store.openRunFromUrl(runId);
    else if (typeof groupId === 'string' && UUID_PATTERN.test(groupId)) {
      void experiments
        .isChild(groupId, runId)
        .then(async belongs => {
          if (!viewActive.value || route.query.experiment_id !== groupId || route.query.run_id !== runId) return;
          if (!belongs) {
            routeError.value = '子 Run 不属于当前实验组或尚未物化';
            return;
          }
          if (viewActive.value && route.query.experiment_id === groupId && route.query.run_id === runId)
            await store.openRunFromUrl(runId);
        })
        .catch(() => {
          if (viewActive.value && route.query.experiment_id === groupId && route.query.run_id === runId)
            routeError.value = '无法验证实验组与子 Run 关联';
        });
    } else routeError.value = 'experiment_id 必须是规范 UUID';
  }
}

watch(
  () => [route.query.experiment_id, route.query.run_id],
  () => {
    if (!viewActive.value) return;
    const value = route.query.experiment_id;
    if (typeof value === 'string' && UUID_PATTERN.test(value) && experiments.selectedExperimentId !== value)
      void experiments.openGroup(value);
    restoreRouteRun();
  }
);

function activateView(): void {
  if (viewActive.value) return;
  viewActive.value = true;
  void store.loadCapabilities();
  void store.refreshRecentRuns();
  void experiments.loadHistory();
  if (typeof route.query.experiment_id === 'string' && UUID_PATTERN.test(route.query.experiment_id))
    void experiments.openGroup(route.query.experiment_id);
  restoreRouteRun();
}

onMounted(activateView);
onActivated(activateView);

function openRun(runId: Uuid): void {
  if (route.query.run_id === runId) {
    if (store.selectedRunId !== runId) void store.openRunFromUrl(runId);
    return;
  }
  void router.replace({ query: { ...route.query, run_id: runId } });
}

function refresh(): void {
  void store.refreshCurrentView();
}

function cancel(runId: Uuid): void {
  void store.cancelSelectedRun(runId);
}

function releaseViewOnce(): void {
  if (!viewActive.value) return;
  viewActive.value = false;
  store.releaseView();
  experiments.release();
}

onBeforeRouteLeave(releaseViewOnce);
onDeactivated(releaseViewOnce);
onBeforeUnmount(releaseViewOnce);
</script>

<template>
  <CockpitPanel
    :run-view="visibleRunView"
    :recent-runs="store.recentRuns"
    :comparisons="store.comparisons"
    :busy="store.busy"
    :error="routeError ?? store.error"
    @open-run="openRun"
    @refresh="refresh"
    @cancel="cancel"
  />
</template>
