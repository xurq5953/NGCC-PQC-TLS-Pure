<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router';
import type { Uuid } from '@/service/pqc/generated/contracts';
import definitions from '@/service/pqc/generated/defs.json';
import { usePqcRunStore } from '@/service/pqc/store';
import CockpitPanel from './modules/cockpit-panel.vue';

defineOptions({ name: 'PqcCockpitRoute' });

const store = usePqcRunStore();
const route = useRoute();
const router = useRouter();
const UUID_PATTERN = new RegExp(definitions.$defs.uuid.pattern);
const viewActive = ref(false);
const routeError = ref<string | null>(null);

function parseRunId(value: unknown): Uuid | null {
  return typeof value === 'string' && UUID_PATTERN.test(value) ? value : null;
}

const visibleRunView = computed(() => {
  if (route.query.run_id === undefined) return store.runView;
  const id = parseRunId(route.query.run_id);
  return id && store.runView?.summary.run_id === id ? store.runView : null;
});

function restoreRouteRun(): void {
  if (!viewActive.value) return;
  const value = route.query.run_id;
  const runId = value === undefined ? store.selectedRunId : parseRunId(value);
  routeError.value = value !== undefined && !runId ? 'run_id 必须符合协议的规范 UUID；未读取该 Run。' : null;
  if (routeError.value) store.releaseView();
  else if (!store.capabilities) void store.loadCapabilities();
  if (runId) void store.openRunFromUrl(runId);
}

watch(() => route.query.run_id, restoreRouteRun);

function activateView(): void {
  if (viewActive.value) return;
  viewActive.value = true;
  void store.loadCapabilities();
  restoreRouteRun();
  void store.refreshRecentRuns();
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
