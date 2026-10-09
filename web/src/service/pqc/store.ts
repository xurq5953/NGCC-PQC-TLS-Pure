/** Shared Run state and bounded, cancellable control polling. */
import { computed, ref } from 'vue';
import { defineStore } from 'pinia';
import type { Uuid } from '@/service/pqc/generated/contracts';
import { observationDetails } from './observations';
import type { ObservationBinding } from './observations';
import {
  cancelRun as apiCancelRun,
  createRun as apiCreateRun,
  fetchArtifact as apiFetchArtifact,
  fetchArtifactManifest as apiFetchArtifactManifest,
  fetchCapabilities as apiFetchCapabilities,
  fetchDataset as apiFetchDataset,
  fetchDatasetItems as apiFetchDatasetItems,
  fetchRecentRuns as apiFetchRecentRuns,
  fetchRunEvents as apiFetchRunEvents,
  fetchRunItems as apiFetchRunItems,
  fetchRunResult as apiFetchRunResult,
  fetchRunSummary as apiFetchRunSummary,
  freezeDataset as apiFreezeDataset,
  generateDataset as apiGenerateDataset
} from './api';
import type {
  ArtifactContent,
  ArtifactManifest,
  CapabilitiesResponse,
  ComparedRun,
  CreateRunRequest,
  DatasetItemsPage,
  DatasetOverview,
  ObservedRunDetails,
  RunItemsPage,
  RunSummary,
  RunView,
  StartSelection,
  ViewDisplayMode
} from './types';
import { EVENT_PAGE_SIZE, EVENT_POLL_MS, PAGE_SIZE, SUMMARY_POLL_MS } from './types';
import type { RunEvent, RunResult, RunState } from '@/service/pqc/generated/contracts';

const ACTIVE_STATES = new Set<RunState>(['QUEUED', 'PREFLIGHT', 'PREPARING', 'RUNNING', 'FINALIZING']);

function isActiveState(state: RunState | null | undefined): boolean {
  return state != null && ACTIVE_STATES.has(state);
}

function safeMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return 'PQC control request failed';
}

function datasetOverview(dataset: import('@/service/pqc/generated/contracts').Dataset): DatasetOverview {
  const { items: _items, ...overview } = dataset;
  return overview;
}

function deriveLiveCurve(runId: Uuid, events: RunEvent[]): RunResult['acceptance_curve'] {
  const acceptedPayments = new Set<string>();
  const points: RunResult['acceptance_curve'] = [];

  for (const event of [...events].sort((left, right) => left.seq - right.seq)) {
    if (
      event.run_id !== runId ||
      event.event_type !== 'ITEM_RESULT' ||
      event.elapsed_ms === null ||
      event.payment_id === null ||
      event.item_result?.state !== 'ACCEPTED' ||
      acceptedPayments.has(event.payment_id)
    ) {
      continue;
    }

    acceptedPayments.add(event.payment_id);
    points.push({ elapsed_ms: event.elapsed_ms, unique_accepted: acceptedPayments.size });
  }

  return points;
}

export const usePqcRunStore = defineStore('pqc-run', () => {
  const capabilities = ref<CapabilitiesResponse | null>(null);
  const capabilitiesLoading = ref(false);
  const dataset = ref<DatasetOverview | null>(null);
  const datasetItemsPage = ref<DatasetItemsPage | null>(null);
  const datasetPageNumber = ref(1);

  const selectedRunId = ref<Uuid | null>(null);
  const summary = ref<RunSummary | null>(null);
  const result = ref<RunResult | null>(null);
  const displayMode = ref<ViewDisplayMode>('history');
  const detailsPacketId = ref<string | null>(null);
  const details = ref<ObservedRunDetails | null>(null);
  const runItemsPage = ref<RunItemsPage | null>(null);
  const runPageNumber = ref(1);
  const events = ref<RunEvent[]>([]);
  const eventCursor = ref(0);
  const artifactManifest = ref<ArtifactManifest | null>(null);
  const downloadedArtifact = ref<ArtifactContent | null>(null);
  const recentRuns = ref<RunSummary[]>([]);
  const comparisons = ref<ComparedRun[]>([]);
  const demoSelected = ref(false);
  const busyAction = ref<string | null>(null);
  const startPending = ref(false);
  const cancelPending = ref(false);
  const error = ref<string | null>(null);
  const catchupPending = ref(false);
  const released = ref(false);

  let runGeneration = 0;
  let summaryRevision = 0;
  let datasetGeneration = 0;
  let datasetPageGeneration = 0;
  let runPageGeneration = 0;
  let capabilitiesGeneration = 0;
  let recentGeneration = 0;
  let detailsGeneration = 0;
  let summaryTimer: ReturnType<typeof setTimeout> | null = null;
  let eventTimer: ReturnType<typeof setTimeout> | null = null;
  let summaryFlight: Promise<void> | null = null;
  let eventFlight: Promise<void> | null = null;
  let startFlight: Promise<RunSummary | null> | null = null;
  let cancelFlight: Promise<void> | null = null;
  let terminalFlight: Promise<void> | null = null;
  let terminalFlightKey: string | null = null;
  let recentFlight: Promise<void> | null = null;
  let capabilitiesFlight: Promise<void> | null = null;
  let datasetFlight: Promise<DatasetOverview | null> | null = null;
  let datasetPageFlight: Promise<void> | null = null;
  let runPageFlight: Promise<void> | null = null;
  let runPageController = new AbortController();
  let recentController = new AbortController();
  let runController = new AbortController();
  let datasetController = new AbortController();
  let datasetPageController = new AbortController();
  let capabilitiesController = new AbortController();
  const acceptedEventKeys = new Set<string>();
  const resultFlights = new Map<Uuid, { signal: AbortSignal; promise: Promise<RunResult | null> }>();

  const active = computed(() => isActiveState(summary.value?.state));
  const canCancel = computed(
    () =>
      displayMode.value === 'realtime' &&
      active.value &&
      summary.value !== null &&
      selectedRunId.value === summary.value.run_id &&
      !cancelPending.value
  );
  const demoAvailable = computed(() => capabilities.value?.demo_mode === true);
  const signatureCapabilities = computed(() =>
    (capabilities.value?.algorithms ?? []).filter(({ manifest }) => manifest.kind === 'signature')
  );
  const selectableSignatureCapabilities = computed(() =>
    signatureCapabilities.value.filter(({ capability }) => capability.available)
  );
  const acceptanceCurve = computed(() => {
    if (result.value) return result.value.acceptance_curve;
    if (!selectedRunId.value) return [];
    return deriveLiveCurve(selectedRunId.value, events.value);
  });
  const runView = computed<RunView | null>(() => {
    const currentSummary = summary.value;
    if (!currentSummary || selectedRunId.value !== currentSummary.run_id) return null;

    return {
      summary: currentSummary,
      result: result.value,
      displayMode: displayMode.value,
      detailsPacketId: detailsPacketId.value,
      details: details.value,
      items: runItemsPage.value?.run_id === currentSummary.run_id ? runItemsPage.value.items : [],
      events: events.value,
      acceptanceCurve: acceptanceCurve.value,
      // Neither RunResult nor RunEvent has a dedicated curve reason field.
      acceptanceCurveReasonCode: null
    };
  });
  const busy = computed(() => busyAction.value !== null || startPending.value || cancelPending.value);

  function clearTimers(): void {
    if (summaryTimer !== null) clearTimeout(summaryTimer);
    if (eventTimer !== null) clearTimeout(eventTimer);
    summaryTimer = null;
    eventTimer = null;
  }

  function beginRunScope(runId: Uuid | null): number {
    runGeneration += 1;
    summaryRevision += 1;
    detailsGeneration += 1;
    clearTimers();
    runController.abort();
    runController = new AbortController();
    runPageController.abort();
    runPageController = new AbortController();
    runPageGeneration += 1;
    recentGeneration += 1;
    recentController.abort();
    recentController = new AbortController();
    recentFlight = null;
    summaryFlight = null;
    eventFlight = null;
    terminalFlight = null;
    terminalFlightKey = null;
    acceptedEventKeys.clear();
    catchupPending.value = false;
    selectedRunId.value = runId;
    summary.value = null;
    result.value = null;
    displayMode.value = 'history';
    detailsPacketId.value = null;
    details.value = null;
    runItemsPage.value = null;
    runPageNumber.value = 1;
    events.value = [];
    eventCursor.value = 0;
    artifactManifest.value = null;
    downloadedArtifact.value = null;
    error.value = null;
    released.value = false;
    return runGeneration;
  }

  function isRunScopeCurrent(generation: number, runId?: Uuid): boolean {
    return !released.value && generation === runGeneration && (runId === undefined || selectedRunId.value === runId);
  }

  function isDatasetScopeCurrent(generation: number, datasetId?: Uuid): boolean {
    return generation === datasetGeneration && (datasetId === undefined || dataset.value?.dataset_id === datasetId);
  }

  function setError(caught: unknown, generation?: number, runId?: Uuid): void {
    if (generation !== undefined && !isRunScopeCurrent(generation, runId)) return;
    error.value = safeMessage(caught);
  }

  function setDemoSelected(selected: boolean): void {
    // Server availability and the user's explicit choice remain independent.
    demoSelected.value = selected && demoAvailable.value;
  }

  async function loadCapabilities(): Promise<void> {
    if (capabilitiesFlight) return capabilitiesFlight;
    released.value = false;
    capabilitiesController.abort();
    capabilitiesController = new AbortController();
    const controller = capabilitiesController;
    const generation = ++capabilitiesGeneration;
    capabilitiesLoading.value = true;
    const flight = (async () => {
      try {
        const loaded = await apiFetchCapabilities({ signal: controller.signal });
        if (controller.signal.aborted || generation !== capabilitiesGeneration) return;
        capabilities.value = loaded;
        if (!demoAvailable.value) demoSelected.value = false;
      } catch (caught) {
        if (!controller.signal.aborted && generation === capabilitiesGeneration) {
          capabilities.value = null;
          demoSelected.value = false;
          setError(caught);
        }
      }
    })();
    capabilitiesFlight = flight;
    try {
      await flight;
    } finally {
      if (capabilitiesFlight === flight) {
        capabilitiesFlight = null;
        capabilitiesLoading.value = false;
      }
    }
  }

  function invalidateDatasetRequests(): number {
    datasetGeneration += 1;
    datasetPageGeneration += 1;
    datasetController.abort();
    datasetPageController.abort();
    datasetController = new AbortController();
    datasetPageController = new AbortController();
    datasetFlight = null;
    datasetPageFlight = null;
    return datasetGeneration;
  }

  async function loadDatasetPageFor(generation: number, datasetId: Uuid, page: number): Promise<void> {
    if (!isDatasetScopeCurrent(generation, datasetId)) return;
    const boundedPage = Math.max(1, Math.trunc(page));
    if (datasetItemsPage.value?.page === boundedPage) return;
    datasetPageNumber.value = boundedPage;
    datasetPageGeneration += 1;
    const pageGeneration = datasetPageGeneration;
    datasetPageController.abort();
    datasetPageController = new AbortController();
    const controller = datasetPageController;
    const flight = (async () => {
      try {
        const pageResult = await apiFetchDatasetItems(datasetId, boundedPage, { signal: controller.signal });
        if (
          !controller.signal.aborted &&
          isDatasetScopeCurrent(generation, datasetId) &&
          pageGeneration === datasetPageGeneration &&
          datasetPageNumber.value === boundedPage
        ) {
          datasetItemsPage.value = pageResult;
        }
      } catch (caught) {
        if (!controller.signal.aborted && isDatasetScopeCurrent(generation, datasetId)) setError(caught);
      }
    })();
    datasetPageFlight = flight;
    try {
      await flight;
    } finally {
      if (datasetPageFlight === flight) datasetPageFlight = null;
    }
  }

  async function generateNewDataset(n: number, seed: number): Promise<DatasetOverview | null> {
    if (busyAction.value !== null) return null;
    busyAction.value = 'dataset-generate';
    const generation = invalidateDatasetRequests();
    const controller = datasetController;
    error.value = null;
    try {
      const generated = await apiGenerateDataset({ n, seed }, { signal: controller.signal });
      if (controller.signal.aborted || !isDatasetScopeCurrent(generation)) return null;
      dataset.value = datasetOverview(generated);
      datasetItemsPage.value = null;
      await loadDatasetPageFor(generation, generated.dataset_id, 1);
      return dataset.value;
    } catch (caught) {
      if (!controller.signal.aborted && isDatasetScopeCurrent(generation)) setError(caught);
      return null;
    } finally {
      if (busyAction.value === 'dataset-generate') busyAction.value = null;
    }
  }

  async function loadDataset(datasetId: Uuid, expectedRunId?: Uuid): Promise<DatasetOverview | null> {
    const generation = invalidateDatasetRequests();
    const controller = datasetController;
    datasetItemsPage.value = null;
    datasetPageNumber.value = 1;
    error.value = null;
    const flight = (async () => {
      try {
        const loaded = await apiFetchDataset(datasetId, { signal: controller.signal });
        if (controller.signal.aborted || !isDatasetScopeCurrent(generation)) return null;
        if (expectedRunId && (selectedRunId.value !== expectedRunId || summary.value?.dataset_id !== datasetId))
          return null;
        if (expectedRunId && summary.value?.dataset_digest !== loaded.dataset_digest) {
          throw new Error('Restored Dataset digest does not match the selected Run.');
        }
        dataset.value = datasetOverview(loaded);
        await loadDatasetPageFor(generation, datasetId, 1);
        return dataset.value;
      } catch (caught) {
        if (!controller.signal.aborted && isDatasetScopeCurrent(generation)) setError(caught);
        return null;
      }
    })();
    datasetFlight = flight;
    try {
      return await flight;
    } finally {
      if (datasetFlight === flight) datasetFlight = null;
    }
  }

  async function freezeCurrentDataset(datasetId = dataset.value?.dataset_id): Promise<DatasetOverview | null> {
    if (!datasetId || dataset.value?.dataset_id !== datasetId || busyAction.value !== null) return null;
    busyAction.value = 'dataset-freeze';
    const generation = datasetGeneration;
    error.value = null;
    try {
      const frozen = await apiFreezeDataset(datasetId, { signal: datasetController.signal });
      if (!isDatasetScopeCurrent(generation, datasetId)) return null;
      dataset.value = datasetOverview(frozen);
      return dataset.value;
    } catch (caught) {
      if (isDatasetScopeCurrent(generation, datasetId)) setError(caught);
      return null;
    } finally {
      if (busyAction.value === 'dataset-freeze') busyAction.value = null;
    }
  }

  async function setDatasetPage(page: number): Promise<void> {
    const datasetId = dataset.value?.dataset_id;
    if (!datasetId) return;
    await loadDatasetPageFor(datasetGeneration, datasetId, page);
  }

  function applyEvents(generation: number, runId: Uuid, received: RunEvent[]): number {
    if (!isRunScopeCurrent(generation, runId)) return 0;
    const additions: RunEvent[] = [];
    const ordered = [...received].sort((left, right) => left.seq - right.seq);

    for (const event of ordered) {
      const key = `${event.run_id}:${event.seq}`;
      if (event.run_id !== runId || event.seq <= eventCursor.value || acceptedEventKeys.has(key)) continue;
      acceptedEventKeys.add(key);
      additions.push(event);
      eventCursor.value = event.seq;
    }

    if (additions.length === 0) return 0;
    events.value = [...events.value, ...additions].sort((left, right) => left.seq - right.seq);

    const page = runItemsPage.value;
    if (page?.run_id === runId && page.page === runPageNumber.value) {
      const rows = new Map(page.items.map(item => [item.payment_id, item]));
      for (const event of additions) {
        if (event.event_type === 'ITEM_RESULT' && event.payment_id && event.item_result && rows.has(event.payment_id)) {
          rows.set(event.payment_id, event.item_result);
        }
      }
      runItemsPage.value = { ...page, items: [...rows.values()] };
    }

    return additions.length;
  }

  async function catchUpEvents(generation: number, runId: Uuid): Promise<void> {
    if (eventFlight) return eventFlight;
    const flight = (async () => {
      let pageCount = 0;
      try {
        while (isRunScopeCurrent(generation, runId) && pageCount < 10) {
          const before = eventCursor.value;
          const batch = await apiFetchRunEvents(runId, before, { signal: runController.signal });
          if (!isRunScopeCurrent(generation, runId)) return;
          const accepted = applyEvents(generation, runId, batch);
          pageCount += 1;
          if (batch.length < EVENT_PAGE_SIZE || accepted === 0 || eventCursor.value === before) {
            catchupPending.value = false;
            return;
          }
        }
        catchupPending.value = pageCount >= 10;
      } catch (caught) {
        if (isRunScopeCurrent(generation, runId)) setError(caught, generation, runId);
      }
    })();
    eventFlight = flight;
    try {
      await flight;
    } finally {
      if (eventFlight === flight) eventFlight = null;
    }
  }

  async function loadRunPageFor(generation: number, runId: Uuid, page: number, force = false): Promise<void> {
    if (!isRunScopeCurrent(generation, runId)) return;
    const boundedPage = Math.max(1, Math.trunc(page));
    if (
      !force &&
      runItemsPage.value?.run_id === runId &&
      runItemsPage.value.page === boundedPage &&
      result.value?.run_id !== runId
    ) {
      runPageNumber.value = boundedPage;
      return;
    }
    runPageNumber.value = boundedPage;
    runPageGeneration += 1;
    const pageGeneration = runPageGeneration;
    runPageController.abort();
    runPageController = new AbortController();
    const controller = runPageController;
    if (result.value?.run_id === runId) {
      controller.abort();
      const start = (boundedPage - 1) * PAGE_SIZE;
      runItemsPage.value = {
        run_id: runId,
        page: boundedPage,
        page_size: PAGE_SIZE,
        total: result.value.items.length,
        items: result.value.items.slice(start, start + PAGE_SIZE)
      };
      return;
    }

    const flight = (async () => {
      try {
        const pageResult = await apiFetchRunItems(runId, boundedPage, { signal: controller.signal });
        if (
          !controller.signal.aborted &&
          isRunScopeCurrent(generation, runId) &&
          runPageGeneration === pageGeneration &&
          runPageNumber.value === boundedPage &&
          pageResult.run_id === runId
        ) {
          runItemsPage.value = pageResult;
        }
      } catch (caught) {
        if (!controller.signal.aborted && isRunScopeCurrent(generation, runId)) setError(caught, generation, runId);
      }
    })();
    runPageFlight = flight;
    try {
      await flight;
    } finally {
      if (runPageFlight === flight) runPageFlight = null;
    }
  }

  function scheduleSummary(generation: number, runId: Uuid, delay: number = SUMMARY_POLL_MS): void {
    if (!isRunScopeCurrent(generation, runId) || !isActiveState(summary.value?.state)) return;
    if (summaryTimer !== null) clearTimeout(summaryTimer);
    summaryTimer = setTimeout(() => {
      summaryTimer = null;
      void pollSummary(generation, runId);
    }, delay);
  }

  function scheduleEvents(generation: number, runId: Uuid, delay: number = EVENT_POLL_MS): void {
    if (!isRunScopeCurrent(generation, runId) || !isActiveState(summary.value?.state)) return;
    if (eventTimer !== null) clearTimeout(eventTimer);
    eventTimer = setTimeout(() => {
      eventTimer = null;
      void pollEvents(generation, runId);
    }, delay);
  }

  async function readAndApplySummary(generation: number, runId: Uuid): Promise<void> {
    const revision = ++summaryRevision;
    const next = await apiFetchRunSummary(runId, { signal: runController.signal });
    if (!isRunScopeCurrent(generation, runId) || next.run_id !== runId || revision !== summaryRevision) return;
    summary.value = next;
    if (!isActiveState(next.state)) {
      displayMode.value = 'history';
      void finishTerminal(generation, runId);
    }
  }

  async function pollSummary(generation: number, runId: Uuid): Promise<void> {
    if (!isRunScopeCurrent(generation, runId) || !isActiveState(summary.value?.state)) return;
    if (summaryFlight) return summaryFlight;
    const flight = (async () => {
      try {
        await readAndApplySummary(generation, runId);
      } catch (caught) {
        if (isRunScopeCurrent(generation, runId)) setError(caught, generation, runId);
      }
    })();
    summaryFlight = flight;
    try {
      await flight;
    } finally {
      if (summaryFlight === flight) summaryFlight = null;
      if (isRunScopeCurrent(generation, runId) && isActiveState(summary.value?.state)) {
        scheduleSummary(generation, runId);
      }
    }
  }

  async function pollEvents(generation: number, runId: Uuid): Promise<void> {
    if (!isRunScopeCurrent(generation, runId) || !isActiveState(summary.value?.state)) return;
    await catchUpEvents(generation, runId);
    if (isRunScopeCurrent(generation, runId) && isActiveState(summary.value?.state)) {
      scheduleEvents(generation, runId, catchupPending.value ? 0 : EVENT_POLL_MS);
    }
  }

  async function readRunResultOnce(runId: Uuid, signal: AbortSignal): Promise<RunResult | null> {
    // Current-Run completion and history comparison can read the same result.
    // Share that HTTP request; a new scope waits for a cancelled request to
    // settle before retrying, and never reuses its cancelled response.
    while (true) {
      if (signal.aborted) throw new DOMException('Run result read aborted', 'AbortError');
      const pending = resultFlights.get(runId);
      if (!pending) break;
      try {
        const loaded = await pending.promise;
        if (!pending.signal.aborted) {
          if (signal.aborted) throw new DOMException('Run result read aborted', 'AbortError');
          return loaded;
        }
      } catch (caught) {
        if (!pending.signal.aborted) throw caught;
      }
    }
    const flight = { signal, promise: apiFetchRunResult(runId, { signal }) };
    resultFlights.set(runId, flight);
    try {
      return await flight.promise;
    } finally {
      if (resultFlights.get(runId) === flight) resultFlights.delete(runId);
    }
  }

  async function refreshRecentRuns(force = false): Promise<void> {
    if (recentFlight && !force) return recentFlight;
    released.value = false;
    const generation = runGeneration;
    const requestGeneration = ++recentGeneration;
    recentController.abort();
    recentController = new AbortController();
    const controller = recentController;
    const flight = (async () => {
      try {
        const summaries = await apiFetchRecentRuns({ signal: controller.signal });
        if (controller.signal.aborted || !isRunScopeCurrent(generation) || requestGeneration !== recentGeneration) {
          return;
        }
        recentRuns.value = summaries;
        const complete: ComparedRun[] = [];
        // A queued or failed recent Run may have no committed result. Keep
        // scanning the bounded history until two actual results are found.
        for (const candidate of summaries.slice(0, 20)) {
          if (controller.signal.aborted || !isRunScopeCurrent(generation) || requestGeneration !== recentGeneration)
            return;
          const committed = await readRunResultOnce(candidate.run_id, controller.signal);
          if (committed?.run_id === candidate.run_id) complete.push({ result: committed, displayMode: 'history' });
          if (complete.length === 2) break;
        }
        if (controller.signal.aborted || !isRunScopeCurrent(generation) || requestGeneration !== recentGeneration) {
          return;
        }
        comparisons.value = complete;
      } catch (caught) {
        if (isRunScopeCurrent(generation) && requestGeneration === recentGeneration) setError(caught, generation);
      }
    })();
    recentFlight = flight;
    try {
      await flight;
    } finally {
      if (recentFlight === flight) recentFlight = null;
    }
  }

  async function finishTerminal(generation: number, runId: Uuid): Promise<void> {
    if (!isRunScopeCurrent(generation, runId) || isActiveState(summary.value?.state)) return;
    const key = `${generation}:${runId}`;
    if (terminalFlightKey === key && terminalFlight) return terminalFlight;
    terminalFlightKey = key;
    clearTimers();
    displayMode.value = 'history';

    const flight = (async () => {
      // Drain bounded pages of real events before reading the committed result.
      await catchUpEvents(generation, runId);
      if (!isRunScopeCurrent(generation, runId)) return;

      const [resultRead, manifestRead] = await Promise.allSettled([
        readRunResultOnce(runId, runController.signal),
        apiFetchArtifactManifest(runId, { signal: runController.signal })
      ]);
      if (!isRunScopeCurrent(generation, runId)) return;

      if (resultRead.status === 'fulfilled' && resultRead.value?.run_id === runId) {
        result.value = resultRead.value;
        const page = runPageNumber.value;
        const start = (page - 1) * PAGE_SIZE;
        runItemsPage.value = {
          run_id: runId,
          page,
          page_size: PAGE_SIZE,
          total: resultRead.value.items.length,
          items: resultRead.value.items.slice(start, start + PAGE_SIZE)
        };
      } else {
        result.value = null;
        if (resultRead.status === 'rejected') setError(resultRead.reason, generation, runId);
        // Recovery may close pending outcomes without ITEM_RESULT events.
        await loadRunPageFor(generation, runId, runPageNumber.value, true);
      }

      if (manifestRead.status === 'fulfilled' && manifestRead.value.run_id === runId) {
        artifactManifest.value = manifestRead.value;
        const attempt = result.value?.attempts[0];
        if (attempt && attempt.run_id === runId) await loadObservedRunDetails(attempt);
      } else if (manifestRead.status === 'rejected') {
        setError(manifestRead.reason, generation, runId);
      }

      await refreshRecentRuns(true);
    })();
    terminalFlight = flight;
    try {
      await flight;
    } finally {
      if (terminalFlight === flight) terminalFlight = null;
    }
  }

  async function openRunFromUrl(runId: Uuid, restoreDataset = false): Promise<void> {
    // This is GET-only recovery: a URL run_id must never replay POST /runs.
    const generation = beginRunScope(runId);
    const datasetEpoch = restoreDataset ? invalidateDatasetRequests() : datasetGeneration;
    if (restoreDataset) {
      dataset.value = null;
      datasetItemsPage.value = null;
    }
    try {
      await readAndApplySummary(generation, runId);
      if (!isRunScopeCurrent(generation, runId) || !summary.value) return;
      if (restoreDataset && datasetEpoch === datasetGeneration) {
        await loadDataset(summary.value.dataset_id, runId);
        if (!isRunScopeCurrent(generation, runId)) return;
      }
      displayMode.value = isActiveState(summary.value.state) ? 'realtime' : 'history';
      await Promise.all([
        loadRunPageFor(generation, runId, 1),
        isActiveState(summary.value.state) ? catchUpEvents(generation, runId) : Promise.resolve()
      ]);
      if (!isRunScopeCurrent(generation, runId)) return;
      if (isActiveState(summary.value?.state)) {
        scheduleSummary(generation, runId);
        scheduleEvents(generation, runId, catchupPending.value ? 0 : EVENT_POLL_MS);
      } else {
        await finishTerminal(generation, runId);
      }
    } catch (caught) {
      if (isRunScopeCurrent(generation, runId)) setError(caught, generation, runId);
    }
  }

  async function startSelectedRun(selection: StartSelection): Promise<RunSummary | null> {
    if (startFlight || busyAction.value !== null || startPending.value) return null;
    if (isActiveState(summary.value?.state)) {
      error.value = 'An active Run is already selected.';
      return null;
    }
    const exactCapability = capabilities.value?.algorithms.find(
      ({ manifest }) =>
        manifest.algorithm_id === selection.algorithm.algorithm_id &&
        manifest.parameter_set_id === selection.algorithm.parameter_set_id &&
        manifest.implementation_id === selection.algorithm.implementation_id
    );
    if (!exactCapability || exactCapability.manifest.kind !== 'signature' || !exactCapability.capability.available) {
      error.value = 'Select an available registered signature implementation.';
      return null;
    }
    const selectedDataset = dataset.value;
    if (!selectedDataset || selectedDataset.state !== 'FROZEN') {
      error.value = 'Freeze a Dataset before starting a Run.';
      return null;
    }
    const selectedFaultPlan = selection.fault_plan;
    demoSelected.value = selectedFaultPlan !== null;
    if (selectedFaultPlan !== null && !demoAvailable.value) {
      demoSelected.value = false;
      error.value = 'The selected demonstration is not available on this server.';
      return null;
    }

    const generation = beginRunScope(null);
    startPending.value = true;
    error.value = null;
    const request: CreateRunRequest = {
      dataset_id: selectedDataset.dataset_id,
      algorithm: selection.algorithm,
      tls_profile_id: selection.tls_profile_id,
      packet_size: 100,
      ...(selectedFaultPlan !== null ? { fault_plan: selectedFaultPlan } : {})
    };

    const flight = (async () => {
      try {
        const created = await apiCreateRun(request, { signal: runController.signal });
        if (!isRunScopeCurrent(generation) || created.run_id === '') return null;
        selectedRunId.value = created.run_id;
        summary.value = created;
        displayMode.value = 'realtime';
        result.value = null;
        runPageNumber.value = 1;
        await Promise.all([loadRunPageFor(generation, created.run_id, 1), catchUpEvents(generation, created.run_id)]);
        if (!isRunScopeCurrent(generation, created.run_id)) return null;
        scheduleSummary(generation, created.run_id);
        scheduleEvents(generation, created.run_id, catchupPending.value ? 0 : EVENT_POLL_MS);
        void refreshRecentRuns();
        return created;
      } catch (caught) {
        if (isRunScopeCurrent(generation)) setError(caught, generation);
        return null;
      } finally {
        startPending.value = false;
      }
    })();
    startFlight = flight;
    try {
      return await flight;
    } finally {
      if (startFlight === flight) startFlight = null;
    }
  }

  async function setRunPage(page: number): Promise<void> {
    const runId = selectedRunId.value;
    if (!runId) return;
    await loadRunPageFor(runGeneration, runId, page);
  }

  function setDisplayMode(mode: ViewDisplayMode): void {
    displayMode.value = mode;
  }

  async function loadObservedRunDetails(binding: ObservationBinding): Promise<void> {
    const generation = runGeneration;
    const detailGeneration = ++detailsGeneration;
    const runId = selectedRunId.value;
    if (
      !runId ||
      binding.run_id !== runId ||
      !isRunScopeCurrent(generation, runId) ||
      !result.value?.attempts.some(
        attempt =>
          attempt.run_id === runId &&
          attempt.packet_id === binding.packet_id &&
          attempt.request_id === binding.request_id
      )
    )
      return;
    detailsPacketId.value = binding.packet_id;
    details.value = null;
    const entry =
      artifactManifest.value?.run_id === runId
        ? artifactManifest.value.artifacts.find(value => value.artifact_id === 'observations')
        : undefined;
    if (!entry) return;
    try {
      const content = await downloadAvailableArtifact(runId, entry.artifact_id);
      if (!content || detailGeneration !== detailsGeneration || !isRunScopeCurrent(generation, runId)) return;
      const projected = await observationDetails(runId, entry, content, binding);
      if (
        detailGeneration !== detailsGeneration ||
        !isRunScopeCurrent(generation, runId) ||
        detailsPacketId.value !== binding.packet_id
      )
        return;
      details.value = projected;
    } catch (caught) {
      if (detailGeneration === detailsGeneration && isRunScopeCurrent(generation, runId))
        setError(caught, generation, runId);
    }
  }

  async function cancelSelectedRun(runId: Uuid): Promise<void> {
    // The view/store boundary both block cancellation from history presentation.
    if (!canCancel.value || selectedRunId.value !== runId || cancelFlight) return;
    const generation = runGeneration;
    cancelPending.value = true;
    const flight = (async () => {
      try {
        const updated = await apiCancelRun(runId, { signal: runController.signal });
        if (isRunScopeCurrent(generation, runId) && updated.run_id === runId) {
          summaryRevision += 1;
          summary.value = updated;
          if (!isActiveState(updated.state)) void finishTerminal(generation, runId);
        }
      } catch (caught) {
        if (isRunScopeCurrent(generation, runId)) setError(caught, generation, runId);
      }
    })();
    cancelFlight = flight;
    try {
      await flight;
    } finally {
      if (cancelFlight === flight) {
        cancelFlight = null;
        cancelPending.value = false;
      }
    }
  }

  async function refreshCurrentView(): Promise<void> {
    const generation = runGeneration;
    const runId = selectedRunId.value;
    error.value = null;
    if (runId && isRunScopeCurrent(generation, runId)) {
      if (summaryFlight) await summaryFlight;
      if (!isRunScopeCurrent(generation, runId)) return;
      if (isActiveState(summary.value?.state)) await pollSummary(generation, runId);
      if (!isRunScopeCurrent(generation, runId)) return;
      if (isActiveState(summary.value?.state)) await catchUpEvents(generation, runId);
      else await finishTerminal(generation, runId);
    }
    await refreshRecentRuns();
  }

  async function downloadAvailableArtifact(runId: Uuid, artifactId: string): Promise<ArtifactContent | null> {
    const generation = runGeneration;
    const manifest = artifactManifest.value;
    if (
      !manifest ||
      manifest.run_id !== runId ||
      !manifest.artifacts.some(entry => entry.artifact_id === artifactId) ||
      !isRunScopeCurrent(generation, runId)
    ) {
      return null;
    }
    try {
      const content = await apiFetchArtifact(runId, artifactId, { signal: runController.signal });
      if (!isRunScopeCurrent(generation, runId) || content.run_id !== runId || content.artifact_id !== artifactId)
        return null;
      downloadedArtifact.value = content;
      return content;
    } catch (caught) {
      if (isRunScopeCurrent(generation, runId)) setError(caught, generation, runId);
      return null;
    }
  }

  function releaseView(): void {
    released.value = true;
    runGeneration += 1;
    summaryRevision += 1;
    detailsGeneration += 1;
    datasetGeneration += 1;
    datasetPageGeneration += 1;
    runPageGeneration += 1;
    capabilitiesGeneration += 1;
    recentGeneration += 1;
    clearTimers();
    runController.abort();
    runPageController.abort();
    recentController.abort();
    datasetController.abort();
    datasetPageController.abort();
    capabilitiesController.abort();
    runController = new AbortController();
    runPageController = new AbortController();
    recentController = new AbortController();
    datasetController = new AbortController();
    datasetPageController = new AbortController();
    capabilitiesController = new AbortController();
    summaryFlight = null;
    eventFlight = null;
    terminalFlight = null;
    recentFlight = null;
    capabilitiesFlight = null;
    capabilitiesLoading.value = false;
    datasetFlight = null;
    datasetPageFlight = null;
  }

  return {
    capabilities,
    capabilitiesLoading,
    signatureCapabilities,
    selectableSignatureCapabilities,
    demoAvailable,
    demoSelected,
    dataset,
    datasetItemsPage,
    datasetPageNumber,
    selectedRunId,
    summary,
    result,
    displayMode,
    runItemsPage,
    runPageNumber,
    events,
    eventCursor,
    acceptanceCurve,
    artifactManifest,
    downloadedArtifact,
    recentRuns,
    comparisons,
    runView,
    active,
    canCancel,
    busy,
    busyAction,
    error,
    loadCapabilities,
    setDemoSelected,
    generateNewDataset,
    loadDataset,
    freezeCurrentDataset,
    setDatasetPage,
    startSelectedRun,
    openRunFromUrl,
    setRunPage,
    setDisplayMode,
    loadObservedRunDetails,
    cancelSelectedRun,
    refreshRecentRuns,
    refreshCurrentView,
    downloadAvailableArtifact,
    releaseView
  };
});
