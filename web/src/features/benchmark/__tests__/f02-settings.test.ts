import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { nextTick } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import * as api from '@/service/pqc/benchmark-api';
import { PqcControlError } from '@/service/pqc/control-api';
vi.mock('@/service/pqc/benchmark-api', () => ({
  options: vi.fn(),
  datasets: vi.fn(),
  dataset: vi.fn(),
  createDataset: vi.fn(),
  removeDataset: vi.fn(),
  preview: vi.fn(),
  create: vi.fn(),
  group: vi.fn(),
  history: vi.fn(),
  samples: vi.fn(),
  cancel: vi.fn()
}));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));
const ID = '11111111-1111-4111-8111-111111111111';
const SIG = { algorithm_id: 'ml-dsa', parameter_set_id: '65', implementation_id: 'liboqs-auto' };
const options = {
  signatures: [{ selection: SIG, capability: { available: true } }],
  key_establishments: [
    { id: 'ke-x25519', available: true },
    { id: 'ke-x25519-mlkem768', available: true }
  ],
  tls_authentications: [{ id: 'auth-ecdsa-p256', available: true }],
  network_profiles: [{ id: 'local', available: true }],
  limits: { cases: 200, repeats: 1000, repetitions: 100 }
} as api.Options;
const preview = { can_execute: true, case_count: 1, planned_repeats: 5, planned_messages: 500 };
describe('bench-1 common settings', () => {
  it('read-only analysis activation never schedules a preview POST', async () => {
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    vi.mocked(api.preview).mockClear();
    store.activateReadOnly();
    store.repetitions = 20;
    await vi.advanceTimersByTimeAsync(500);
    expect(api.preview).not.toHaveBeenCalled();
    expect(api.create).not.toHaveBeenCalled();
  });
  beforeEach(() => {
    vi.useFakeTimers();
    vi.resetAllMocks();
    localStorage.clear();
    setActivePinia(createPinia());
    vi.mocked(api.options).mockResolvedValue(structuredClone(options));
    vi.mocked(api.datasets).mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 });
    vi.mocked(api.preview).mockResolvedValue(preview);
    vi.mocked(api.create).mockResolvedValue({ group_id: ID, status: 'queued' });
  });
  afterEach(() => {
    usePqcExperimentStore().release();
    vi.useRealTimers();
  });
  it('uses one bench create with auto data and default 5 repeats', async () => {
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    expect(store.repetitions).toBe(5);
    expect(await store.start()).toBe(ID);
    expect(api.createDataset).not.toHaveBeenCalled();
    expect(api.create).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.create).mock.calls[0][1].dataset).toEqual({ source: 'auto', dataset_id: null });
  });
  it('debounces and rejects stale previews even if abort is ignored', async () => {
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    const pending: ((value: api.Preview) => void)[] = [];
    vi.mocked(api.preview).mockImplementation(
      () =>
        new Promise(resolve => {
          pending.push(resolve);
        })
    );
    store.repetitions = 1;
    await nextTick();
    await vi.advanceTimersByTimeAsync(299);
    expect(pending).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(pending).toHaveLength(1);
    store.repetitions = 20;
    await nextTick();
    await vi.advanceTimersByTimeAsync(300);
    expect(pending).toHaveLength(2);
    pending[1]!({ ...preview, planned_repeats: 20 });
    await nextTick();
    pending[0]!({ ...preview, planned_repeats: 1 });
    await nextTick();
    expect(store.preview?.planned_repeats).toBe(20);
  });
  it('keeps exact request identity after unknown POST outcome and locks double clicks', async () => {
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    vi.mocked(api.create).mockRejectedValueOnce(new Error('lost response'));
    expect(await store.start()).toBeNull();
    const first = vi.mocked(api.create).mock.calls[0];
    const request = store.start();
    expect(await store.start()).toBeNull();
    await request;
    expect(vi.mocked(api.create).mock.calls[1]).toEqual(first);
    expect(api.createDataset).not.toHaveBeenCalled();
  });
  it('enforces exact repeat limits and preserves an explicitly empty saved draft', async () => {
    localStorage.setItem(
      'ngcc-benchmark-bench-1-draft',
      JSON.stringify({
        spec_version: 'bench-1',
        dataset: { source: 'auto', dataset_id: null },
        message_signatures: [],
        key_establishment_ids: [],
        tls_authentication_ids: ['auth-ecdsa-p256'],
        network_profile_ids: ['local'],
        repetitions: 5
      })
    );
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    expect(store.selectedSignatures).toEqual([]);
    expect(store.selectedKeyEstablishmentIds).toEqual([]);
    expect(await store.start()).toBeNull();
    store.repetitions = 101;
    expect(store.submitReason).toContain('1至100');
  });
  it('history reads never submit or cancel and release stops polling', async () => {
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    vi.mocked(api.group).mockResolvedValue({ group_id: ID, status: 'running' } as api.Group);
    vi.mocked(api.samples).mockResolvedValue({ items: [], page: 1, page_size: 20, total: 0 });
    await store.openGroup(ID);
    store.release();
    await vi.advanceTimersByTimeAsync(1500);
    expect(api.group).toHaveBeenCalledTimes(1);
    expect(api.create).not.toHaveBeenCalled();
    expect(api.cancel).not.toHaveBeenCalled();
  });

  it('coalesces duplicate reads and keeps one poll per second within the read quota', async () => {
    const store = usePqcExperimentStore();
    store.activateReadOnly();
    vi.mocked(api.group).mockResolvedValue({ group_id: ID, status: 'running' } as api.Group);
    vi.mocked(api.samples).mockResolvedValue({ items: [], page: 1, page_size: 20, total: 0 });
    await Promise.all([store.openGroup(ID), store.openGroup(ID)]);
    expect(api.group).toHaveBeenCalledTimes(1);
    expect(api.samples).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(59999);
    expect(api.group).toHaveBeenCalledTimes(60);
    expect(api.samples).toHaveBeenCalledTimes(60);
    store.release();
    await vi.advanceTimersByTimeAsync(60000);
    expect(api.group).toHaveBeenCalledTimes(60);
  });

  it('backs off on 2500, blocks manual retries during cooldown, and recovers automatically', async () => {
    const store = usePqcExperimentStore();
    store.activateReadOnly();
    const limited = Object.assign(new PqcControlError('2500', '请求过于频繁'), { code: '2500' });
    vi.mocked(api.group)
      .mockRejectedValueOnce(limited)
      .mockRejectedValueOnce(limited)
      .mockResolvedValue({ group_id: ID, status: 'completed' } as api.Group);
    vi.mocked(api.samples).mockResolvedValue({ items: [], page: 1, page_size: 20, total: 0 });
    await store.openGroup(ID);
    expect(store.groupError).toContain('60 秒');
    await store.openGroup(ID);
    await vi.advanceTimersByTimeAsync(59999);
    expect(api.group).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(store.groupError).toContain('120 秒');
    await vi.advanceTimersByTimeAsync(120000);
    expect(api.group).toHaveBeenCalledTimes(3);
    expect(store.groupError).toBeNull();
    await vi.advanceTimersByTimeAsync(60000);
    expect(api.group).toHaveBeenCalledTimes(3);
  });

  it('cancels a rate-limit retry when leaving the results page', async () => {
    const store = usePqcExperimentStore();
    store.activateReadOnly();
    vi.mocked(api.group).mockRejectedValue(Object.assign(new PqcControlError('2500', '限流'), { code: '2500' }));
    vi.mocked(api.samples).mockResolvedValue({ items: [], page: 1, page_size: 20, total: 0 });
    await store.openGroup(ID);
    store.release();
    await vi.advanceTimersByTimeAsync(120000);
    expect(api.group).toHaveBeenCalledTimes(1);
  });
});
