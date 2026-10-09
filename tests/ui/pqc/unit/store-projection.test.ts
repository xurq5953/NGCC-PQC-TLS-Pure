import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import type {
  Dataset,
  ItemResult,
  Payment,
  RunEvent,
  RunResult,
  TlsProfile,
  Uuid
} from '@/service/pqc/generated/contracts';
import type {
  CapabilityEntry,
  CapabilitiesResponse,
  DatasetItemsPage,
  DatasetOverview,
  RunItemsPage,
  RunSummary
} from '@/service/pqc/types';

const api = vi.hoisted(() => ({
  cancelRun: vi.fn(),
  createRun: vi.fn(),
  fetchArtifact: vi.fn(),
  fetchArtifactManifest: vi.fn(),
  fetchCapabilities: vi.fn(),
  fetchDataset: vi.fn(),
  fetchDatasetItems: vi.fn(),
  fetchRecentRuns: vi.fn(),
  fetchRunEvents: vi.fn(),
  fetchRunItems: vi.fn(),
  fetchRunResult: vi.fn(),
  fetchRunSummary: vi.fn(),
  freezeDataset: vi.fn(),
  generateDataset: vi.fn()
}));

vi.mock('@/service/pqc/api', () => ({
  cancelRun: api.cancelRun,
  createRun: api.createRun,
  fetchArtifact: api.fetchArtifact,
  fetchArtifactManifest: api.fetchArtifactManifest,
  fetchCapabilities: api.fetchCapabilities,
  fetchDataset: api.fetchDataset,
  fetchDatasetItems: api.fetchDatasetItems,
  fetchRecentRuns: api.fetchRecentRuns,
  fetchRunEvents: api.fetchRunEvents,
  fetchRunItems: api.fetchRunItems,
  fetchRunResult: api.fetchRunResult,
  fetchRunSummary: api.fetchRunSummary,
  freezeDataset: api.freezeDataset,
  generateDataset: api.generateDataset
}));

import { usePqcRunStore } from '@/service/pqc/store';

const RUN_ID = '11111111-1111-4111-8111-111111111111' as Uuid;
const OTHER_RUN_ID = '11111111-1111-4111-8111-111111111112' as Uuid;
const DATASET_ID = '22222222-2222-4222-8222-222222222221' as Uuid;
const OTHER_DATASET_ID = '22222222-2222-4222-8222-222222222222' as Uuid;
const PACKET_ID = '33333333-3333-4333-8333-333333333331' as Uuid;
const REQUEST_ID = '44444444-4444-4444-8444-444444444441' as Uuid;
const DIGEST = 'a'.repeat(64);

function payment(paymentId = 'pay-001'): Payment {
  return {
    amount_fen: 2350,
    currency: 'CNY',
    payee_id: 'merchant-2',
    payer_id: 'customer-1',
    payment_id: paymentId,
    purpose: 'fixture payment'
  };
}

function item(paymentId: string, state: ItemResult['state'] = 'PENDING'): ItemResult {
  return { duplicate: false, payload_digest: null, payment_id: paymentId, reason_code: null, state, valid: null };
}

function tlsProfile(): TlsProfile {
  const profileDigest = 'b'.repeat(64);
  return {
    ca_ref: 'fixture-ca',
    cipher_policy: 'TLS_AES_128_GCM_SHA256',
    connection_policy: 'fresh_per_packet',
    early_data: false,
    endpoint_ref: 'fixture-endpoint',
    expected_cert_public_key_type: 'ECDSA P-256',
    expected_group: 'X25519',
    http_version: '1.1',
    id: 'tls-classical-v1',
    schema_version: '1.0.0',
    server_name: 'localhost',
    session_resumption: false,
    source_build_evidence: {
      artifact_sha256: { curl: profileDigest, nginx: profileDigest, openssl: profileDigest },
      build_id: 'fixture-build',
      evidence_ref: 'fixture-evidence',
      evidence_sha256: profileDigest,
      source_commits: {
        curl: 'fixture', liboqs: 'fixture', nginx: 'fixture', openssl: 'fixture', oqs_provider: 'fixture'
      }
    },
    tls_version: '1.3',
    verify_hostname: true,
    verify_peer: true
  };
}

function makeDataset(datasetId = DATASET_ID, state: Dataset['state'] = 'FROZEN'): Dataset {
  return {
    created_at: '2026-10-03T00:00:00Z',
    currency: 'CNY',
    dataset_digest: state === 'FROZEN' ? DIGEST : null,
    dataset_id: datasetId,
    generator_version: 'unit-fixture-v1',
    items: [payment()],
    schema_version: '1.0.0',
    seed: 7,
    state
  };
}

function datasetPage(_datasetId: Uuid, page = 1, payments = [payment()]): DatasetItemsPage {
  return { page, page_size: 50, total: 101, items: payments };
}

function makeSummary(
  runId = RUN_ID,
  state: RunSummary['state'] = 'RUNNING',
  datasetId = DATASET_ID
): RunSummary {
  const profile = tlsProfile();
  const config: RunResult['config'] = {
    algorithm: { algorithm_id: 'ml-dsa-65', implementation_id: 'ref', parameter_set_id: 'ml-dsa-65' },
    concurrency: 1,
    connect_timeout_s: 10,
    connection_policy: 'fresh_per_packet',
    dataset_digest: DIGEST,
    dataset_id: datasetId,
    generator_version: 'unit-fixture-v1',
    packet_size: 100,
    packet_timeout_s: 120,
    run_id: runId,
    run_timeout_s: 600,
    schema_version: '1.0.0',
    threads: 1,
    timing_policy: 'batch-monotonic-v1',
    tls_profile: profile,
    tls_profile_id: profile.id
  };
  return {
    run_id: runId,
    dataset_id: datasetId,
    dataset_digest: DIGEST,
    state,
    config,
    counts: { accepted: 0, duplicate_attempts: 0, not_sent: 0, pending: 1, rejected: 0, total: 1, unknown: 0 },
    created_at: '2026-10-03T00:00:00Z',
    updated_at: '2026-10-03T00:00:01Z'
  };
}

function runPage(runId: Uuid, page = 1, items = [item('pay-001')]): RunItemsPage {
  return { run_id: runId, page, page_size: 50, total: 101, items };
}

function runResult(runId = RUN_ID, items = [item('pay-001', 'UNKNOWN')]): RunResult {
  return {
    acceptance_curve: [],
    accepted_throughput: null,
    attempts: [],
    build_ids: [],
    combined_change: false,
    config: makeSummary(runId).config,
    counts: { accepted: 0, duplicate_attempts: 0, not_sent: 0, pending: 0, rejected: 0, total: items.length, unknown: items.length },
    environment_digest: DIGEST,
    error: null,
    items,
    mode: 'history',
    run_id: runId,
    schema_version: '1.0.0',
    state: 'RECOVERY_REQUIRED',
    throughput_reason_code: 'NOT_MEASURED',
    timings: {
      batch_elapsed_ms: null,
      native_wall_ms: null,
      reason_codes: {
        batch_elapsed_ms: 'NOT_MEASURED',
        native_wall_ms: 'NOT_MEASURED',
        sign_compute_ns: 'NOT_MEASURED',
        tls_phase_observed_ms: 'NOT_MEASURED',
        verify_compute_ns: 'NOT_MEASURED'
      },
      sign_compute_ns: null,
      tls_phase_observed_ms: null,
      verify_compute_ns: null
    }
  };
}

function event(
  runId: Uuid,
  seq: number,
  paymentId: string,
  state: ItemResult['state']
): RunEvent {
  return {
    elapsed_ms: seq * 2,
    event_type: 'ITEM_RESULT',
    item_result: item(paymentId, state),
    occurred_at: '2026-10-03T00:00:02Z',
    packet_id: PACKET_ID,
    payment_id: paymentId,
    reason_code: state === 'UNKNOWN' ? 'TLS_TRANSPORT_ERROR' : null,
    run_id: runId,
    schema_version: '1.0.0',
    seq,
    state: 'RUNNING'
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function capabilities(): CapabilitiesResponse {
  return { algorithms: [], demo_mode: false, tls_profiles: [] };
}

let store: ReturnType<typeof usePqcRunStore>;

beforeEach(() => {
  Object.values(api).forEach(mock => mock.mockReset());
  setActivePinia(createPinia());
  store = usePqcRunStore();
  api.fetchCapabilities.mockResolvedValue(capabilities());
  api.fetchDataset.mockImplementation(async (datasetId: Uuid) => makeDataset(datasetId));
  api.fetchDatasetItems.mockImplementation(async (datasetId: Uuid, page: number) => datasetPage(datasetId, page));
  api.fetchRecentRuns.mockResolvedValue([]);
  api.fetchRunEvents.mockResolvedValue([]);
  api.fetchRunItems.mockImplementation(async (runId: Uuid, page: number) => runPage(runId, page));
  api.fetchRunResult.mockResolvedValue(null);
  api.fetchRunSummary.mockImplementation(async (runId: Uuid) => makeSummary(runId));
  api.fetchArtifactManifest.mockImplementation(async (runId: Uuid) => ({ run_id: runId, artifacts: [] }));
  api.fetchArtifact.mockRejectedValue(new Error('artifact not configured'));
  api.generateDataset.mockImplementation(async ({ seed }: { seed: number }) => ({ ...makeDataset(), seed }));
  api.freezeDataset.mockImplementation(async (datasetId: Uuid) => makeDataset(datasetId));
  api.createRun.mockImplementation(async (request: { dataset_id: Uuid }) => makeSummary(RUN_ID, 'QUEUED', request.dataset_id));
  api.cancelRun.mockImplementation(async (runId: Uuid) => makeSummary(runId, 'CANCELLED'));
});

afterEach(() => {
  store.releaseView();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('PQC run store projections', () => {
  it('keeps a capability failure visible and always ends the loading state', async () => {
    const request = deferred<CapabilitiesResponse>();
    api.fetchCapabilities.mockReturnValue(request.promise);
    const first = store.loadCapabilities();
    const coalesced = store.loadCapabilities();

    expect(store.capabilitiesLoading).toBe(true);
    expect(api.fetchCapabilities).toHaveBeenCalledOnce();
    request.reject(new Error('capabilities unavailable'));
    await Promise.all([first, coalesced]);

    expect(store.capabilitiesLoading).toBe(false);
    expect(store.capabilities).toBeNull();
    expect(store.error).toBe('capabilities unavailable');
  });

  it('ignores a late Dataset response after a newer Dataset load takes ownership', async () => {
    const oldDataset = deferred<Dataset>();
    const newDataset = deferred<Dataset>();
    api.fetchDataset.mockImplementation((datasetId: Uuid) =>
      datasetId === DATASET_ID ? oldDataset.promise : newDataset.promise
    );

    const oldLoad = store.loadDataset(DATASET_ID);
    const newLoad = store.loadDataset(OTHER_DATASET_ID);
    newDataset.resolve(makeDataset(OTHER_DATASET_ID));
    await newLoad;
    oldDataset.resolve(makeDataset(DATASET_ID));
    await oldLoad;

    expect(store.dataset?.dataset_id).toBe(OTHER_DATASET_ID);
    expect(store.datasetItemsPage?.page).toBe(1);
  });

  it('ignores a late Run summary and events from the previous route scope', async () => {
    const lateSummary = deferred<RunSummary>();
    api.fetchRunSummary.mockImplementation((runId: Uuid) =>
      runId === RUN_ID ? lateSummary.promise : Promise.resolve(makeSummary(runId))
    );

    const oldOpen = store.openRunFromUrl(RUN_ID);
    await store.openRunFromUrl(OTHER_RUN_ID);
    lateSummary.resolve(makeSummary(RUN_ID));
    await oldOpen;
    expect(store.summary?.run_id).toBe(OTHER_RUN_ID);

    const eventRace = deferred<RunEvent[]>();
    const eventsStarted = deferred<void>();
    api.fetchRunSummary.mockImplementation(async (runId: Uuid) => makeSummary(runId));
    api.fetchRunEvents.mockImplementation((runId: Uuid) =>
      runId === RUN_ID ? (eventsStarted.resolve(), eventRace.promise) : Promise.resolve([])
    );
    const previousScope = store.openRunFromUrl(RUN_ID);
    await eventsStarted.promise;
    await store.openRunFromUrl(OTHER_RUN_ID);
    eventRace.resolve([event(RUN_ID, 1, 'pay-old', 'ACCEPTED')]);
    await previousScope;

    expect(store.summary?.run_id).toBe(OTHER_RUN_ID);
    expect(store.events).toEqual([]);
    expect(store.acceptanceCurve).toEqual([]);
  });

  it('rejects a delayed page response after a newer 50-row page has loaded', async () => {
    await store.openRunFromUrl(RUN_ID);
    const delayedPage = deferred<RunItemsPage>();
    api.fetchRunItems.mockImplementation((_runId: Uuid, page: number) => {
      if (page === 2) return delayedPage.promise;
      return Promise.resolve(runPage(RUN_ID, page, [item(`pay-page-${page}`)]));
    });

    const pageTwo = store.setRunPage(2);
    const pageThree = store.setRunPage(3);
    await pageThree;
    delayedPage.resolve(runPage(RUN_ID, 2, [item('pay-stale-page')]));
    await pageTwo;

    expect(store.runPageNumber).toBe(3);
    expect(store.runItemsPage?.page).toBe(3);
    expect(store.runView?.items.map(row => row.payment_id)).toEqual(['pay-page-3']);
  });

  it('deduplicates event sequence numbers, excludes UNKNOWN from accepted curves, and updates only visible payment IDs', async () => {
    api.fetchRunItems.mockImplementation(async (runId: Uuid, page: number) =>
      runPage(runId, page, [item('pay-visible'), item('pay-visible-unknown')])
    );
    api.fetchRunEvents.mockResolvedValue([
      event(RUN_ID, 4, 'pay-visible', 'ACCEPTED'),
      event(RUN_ID, 3, 'pay-visible-unknown', 'UNKNOWN'),
      event(RUN_ID, 4, 'pay-visible', 'REJECTED'),
      event(OTHER_RUN_ID, 5, 'pay-foreign', 'ACCEPTED'),
      event(RUN_ID, 6, 'pay-not-on-current-page', 'ACCEPTED')
    ]);

    await store.openRunFromUrl(RUN_ID);

    expect(store.events.map(value => value.seq)).toEqual([3, 4, 6]);
    expect(store.eventCursor).toBe(6);
    expect(store.acceptanceCurve).toEqual([
      { elapsed_ms: 8, unique_accepted: 1 },
      { elapsed_ms: 12, unique_accepted: 2 }
    ]);
    expect(store.runView?.items).toEqual([
      item('pay-visible', 'ACCEPTED'),
      item('pay-visible-unknown', 'UNKNOWN')
    ]);
    expect(store.runView?.items.some(row => row.state === 'ACCEPTED' && row.payment_id === 'pay-visible-unknown')).toBe(false);
  });

  it('starts only one create request when duplicate UI actions overlap', async () => {
    const available: CapabilityEntry = {
      manifest: { algorithm_id: 'ml-dsa-65', implementation_id: 'ref', parameter_set_id: 'ml-dsa-65', kind: 'signature' } as CapabilityEntry['manifest'],
      capability: { available: true } as CapabilityEntry['capability']
    };
    store.capabilities = {
      algorithms: [available],
      demo_mode: false,
      tls_profiles: []
    };
    const datasetOverview = makeDataset() as DatasetOverview;
    store.dataset = datasetOverview;
    const create = deferred<RunSummary>();
    api.createRun.mockReturnValue(create.promise);
    const selection = {
      algorithm: { algorithm_id: 'ml-dsa-65', implementation_id: 'ref', parameter_set_id: 'ml-dsa-65' },
      tls_profile_id: 'tls-classical-v1',
      packet_size: 100,
      fault_plan: null
    } as const;

    const first = store.startSelectedRun(selection);
    const duplicate = await store.startSelectedRun(selection);
    expect(duplicate).toBeNull();
    expect(api.createRun).toHaveBeenCalledOnce();
    expect(api.createRun.mock.calls[0]?.[0]).toMatchObject({ dataset_id: DATASET_ID, packet_size: 100 });

    create.resolve(makeSummary(RUN_ID, 'QUEUED'));
    await first;
    expect(store.summary?.run_id).toBe(RUN_ID);
  });

  it('does not let a delayed pre-cancel summary overwrite the cancellation terminal state', async () => {
    await store.openRunFromUrl(RUN_ID);
    const staleSummary = deferred<RunSummary>();
    api.fetchRunSummary.mockReturnValue(staleSummary.promise);
    api.cancelRun.mockResolvedValue(makeSummary(RUN_ID, 'CANCELLED'));

    const refresh = store.refreshCurrentView();
    await store.cancelSelectedRun(RUN_ID);
    staleSummary.resolve(makeSummary(RUN_ID, 'RUNNING'));
    await refresh;

    expect(store.summary?.state).toBe('CANCELLED');
    expect(store.result).toBeNull();
  });

  it('manual terminal refresh retries a null result and a failed artifact manifest without inventing metrics', async () => {
    api.fetchRunSummary.mockResolvedValue(makeSummary(RUN_ID, 'FAILED'));
    api.fetchRunResult.mockResolvedValueOnce(null).mockResolvedValueOnce(runResult());
    api.fetchArtifactManifest
      .mockRejectedValueOnce(new Error('manifest unavailable'))
      .mockResolvedValueOnce({ run_id: RUN_ID, artifacts: [] });

    await store.openRunFromUrl(RUN_ID);
    expect(store.result).toBeNull();
    expect(store.runView?.result).toBeNull();
    expect(store.error).toBe('manifest unavailable');

    await store.refreshCurrentView();
    expect(api.fetchRunResult).toHaveBeenCalledTimes(2);
    expect(api.fetchArtifactManifest).toHaveBeenCalledTimes(2);
    expect(store.result?.run_id).toBe(RUN_ID);
    expect(store.result?.accepted_throughput).toBeNull();
  });

  it('scans the bounded recent history until it has two committed results', async () => {
    const candidates = Array.from({ length: 20 }, (_, index) => makeSummary(
      `55555555-5555-4555-8555-${String(index + 1).padStart(12, '0')}` as Uuid,
      index < 18 ? 'FAILED' : 'COMPLETED'
    ));
    api.fetchRecentRuns.mockResolvedValue(candidates);
    api.fetchRunResult.mockImplementation(async (runId: Uuid) => {
      const index = candidates.findIndex(value => value.run_id === runId);
      return index >= 18 ? runResult(runId) : null;
    });

    await store.refreshRecentRuns();

    expect(api.fetchRunResult).toHaveBeenCalledTimes(20);
    expect(store.comparisons.map(value => value.result.run_id)).toEqual([
      candidates[18]!.run_id,
      candidates[19]!.run_id
    ]);
    expect(store.comparisons.every(value => value.displayMode === 'history')).toBe(true);
  });

  it('shares the same Run result request between terminal loading and history comparison', async () => {
    const response = deferred<RunResult>();
    let outstanding = 0;
    let maximum = 0;
    api.fetchRunSummary.mockResolvedValue(makeSummary(RUN_ID, 'COMPLETED'));
    api.fetchRecentRuns.mockResolvedValue([makeSummary(RUN_ID, 'COMPLETED')]);
    api.fetchRunResult.mockImplementation(async () => {
      outstanding += 1;
      maximum = Math.max(maximum, outstanding);
      try {
        return await response.promise;
      } finally {
        outstanding -= 1;
      }
    });

    const opening = store.openRunFromUrl(RUN_ID);
    await vi.waitFor(() => expect(api.fetchRunResult).toHaveBeenCalledOnce());
    const comparison = store.refreshRecentRuns();
    await vi.waitFor(() => expect(api.fetchRecentRuns).toHaveBeenCalledOnce());
    expect(api.fetchRunResult).toHaveBeenCalledOnce();
    response.resolve(runResult());
    await Promise.all([opening, comparison]);

    expect(maximum).toBe(1);
    expect(store.result?.run_id).toBe(RUN_ID);
    expect(store.comparisons[0]?.result.run_id).toBe(RUN_ID);
  });

  it('keeps request flights coalesced and release aborts requests and clears both poll timers', async () => {
    vi.useFakeTimers();
    const capabilitiesRequest = deferred<CapabilitiesResponse>();
    api.fetchCapabilities.mockReturnValue(capabilitiesRequest.promise);
    const capA = store.loadCapabilities();
    const capB = store.loadCapabilities();
    expect(api.fetchCapabilities).toHaveBeenCalledOnce();
    capabilitiesRequest.resolve(capabilities());
    await Promise.all([capA, capB]);

    const recentRequest = deferred<RunSummary[]>();
    api.fetchRecentRuns.mockReturnValue(recentRequest.promise);
    const recentA = store.refreshRecentRuns();
    const recentB = store.refreshRecentRuns();
    expect(api.fetchRecentRuns).toHaveBeenCalledOnce();
    recentRequest.resolve([]);
    await Promise.all([recentA, recentB]);

    await store.openRunFromUrl(RUN_ID);
    expect(vi.getTimerCount()).toBe(2);
    const signals = [
      api.fetchRunSummary.mock.calls.at(-1)?.[1]?.signal,
      api.fetchRunItems.mock.calls.at(-1)?.[2]?.signal,
      api.fetchRunEvents.mock.calls.at(-1)?.[2]?.signal
    ].filter((signal): signal is AbortSignal => signal !== undefined && typeof signal.aborted === 'boolean');

    store.releaseView();

    expect(vi.getTimerCount()).toBe(0);
    expect(signals.length).toBeGreaterThan(0);
    expect(signals.every(signal => signal.aborted)).toBe(true);
  });
});
