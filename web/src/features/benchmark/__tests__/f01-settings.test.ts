import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { nextTick } from 'vue';
import type {
  DatasetSummary,
  ExperimentGroupSummary,
  ExperimentOptions,
  ExperimentPreview
} from '@/service/pqc/generated/contracts';
import { usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';
import * as api from '@/service/pqc/api';

vi.mock('@/service/pqc/api', () => ({
  fetchExperimentOptions: vi.fn(),
  fetchDatasets: vi.fn(),
  createManagedDatasets: vi.fn(),
  fetchDatasetSummary: vi.fn(),
  deleteDataset: vi.fn(),
  previewExperiment: vi.fn(),
  createExperiment: vi.fn(),
  fetchExperiment: vi.fn(),
  fetchExperimentResults: vi.fn(),
  fetchExperiments: vi.fn(),
  cancelExperiment: vi.fn(),
  isExperimentChild: vi.fn(),
  PqcControlError: class extends Error {}
}));
const ID = '11111111-1111-4111-8111-111111111111';
const SIG = { algorithm_id: 'ml-dsa', parameter_set_id: 'ml-dsa-65', implementation_id: 'liboqs-auto' };
const dataset = {
  dataset_id: ID,
  display_name: '测试数据',
  item_count: 100,
  state: 'FROZEN',
  deleted_at: null
} as DatasetSummary;
const options = {
  catalog_revision: 'c'.repeat(64),
  signatures: [{ selection: SIG, capability: { available: true } }],
  key_establishments: [
    { key_establishment_id: 'ke-classical-x25519', expected_group: 'X25519', available: true },
    { key_establishment_id: 'ke-hybrid-x25519-mlkem768', expected_group: 'X25519MLKEM768', available: true }
  ],
  scenarios: [{ id: 'normal', available: true }],
  limits: { cases: 200, datasets: 20, item_executions: 100000 }
} as ExperimentOptions;
const preview = {
  can_execute: true,
  preview_hash: 'b'.repeat(64),
  invalid_selections: []
} as unknown as ExperimentPreview;
const group = { experiment_id: ID, status: 'COMPLETED' } as ExperimentGroupSummary;

function prepared(): ReturnType<typeof usePqcExperimentStore> {
  const store = usePqcExperimentStore();
  store.options = structuredClone(options);
  store.selectedSignatures = [{ ...SIG }];
  store.selectedKeyEstablishmentIds = ['ke-classical-x25519'];
  return store;
}
function existing(): ReturnType<typeof usePqcExperimentStore> {
  const store = prepared();
  store.knownDatasets[ID] = { ...dataset };
  store.selectDataset(ID);
  return store;
}

describe('F01 automatic preview and single launch', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    setActivePinia(createPinia());
    vi.resetAllMocks();
    vi.mocked(api.fetchExperimentOptions).mockResolvedValue(structuredClone(options));
    vi.mocked(api.fetchDatasets).mockResolvedValue({
      page: 1,
      page_size: 20,
      total: 1,
      items: [structuredClone(dataset)]
    });
    vi.mocked(api.fetchDatasetSummary).mockResolvedValue(dataset);
    vi.mocked(api.createManagedDatasets).mockResolvedValue({
      control_contract_version: '1.1.0',
      datasets: [structuredClone(dataset)]
    });
    vi.mocked(api.previewExperiment).mockResolvedValue(preview);
    vi.mocked(api.createExperiment).mockResolvedValue(group);
    vi.mocked(api.fetchExperiment).mockResolvedValue(group);
    vi.mocked(api.fetchExperimentResults).mockResolvedValue({ page: 1, page_size: 20, total: 0, items: [] });
    vi.mocked(api.fetchExperiments).mockResolvedValue({ page: 1, page_size: 20, total: 1, items: [group] });
  });
  afterEach(() => {
    usePqcExperimentStore().release();
    vi.useRealTimers();
  });

  it('chooses one exact default and never creates data during initialization or auto preview', async () => {
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    await vi.advanceTimersByTimeAsync(350);
    expect(store.selectedSignatures).toEqual([SIG]);
    expect(store.selectedKeyEstablishmentIds).toEqual(['ke-hybrid-x25519-mlkem768']);
    expect(api.createManagedDatasets).not.toHaveBeenCalled();
    expect(api.previewExperiment).not.toHaveBeenCalled();
    expect(store.submitReason).toBeNull();
    expect(await store.start()).toBe(ID);
    expect(api.createManagedDatasets).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.createManagedDatasets).mock.calls[0][0].counts).toEqual([100]);
    expect(vi.mocked(api.createExperiment).mock.calls[0][0].dataset_ids).toEqual([ID]);
    expect(vi.mocked(api.createExperiment).mock.calls[0][0].scenarios).toEqual(['normal']);
  });

  it('debounces 300ms and ignores an out-of-order response even if the API ignores abort', async () => {
    const store = existing();
    const pending: ((value: ExperimentPreview) => void)[] = [];
    vi.mocked(api.previewExperiment).mockImplementation(
      () =>
        new Promise(resolve => {
          pending.push(resolve);
        })
    );
    await vi.advanceTimersByTimeAsync(299);
    expect(api.previewExperiment).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(pending).toHaveLength(1);
    store.selectedKeyEstablishmentIds = ['ke-hybrid-x25519-mlkem768'];
    expect(store.preview).toBeNull();
    await vi.advanceTimersByTimeAsync(300);
    expect(pending).toHaveLength(2);
    pending[1]({ ...preview, preview_hash: 'new' });
    await nextTick();
    pending[0]({ ...preview, preview_hash: 'old' });
    await nextTick();
    expect(store.preview?.preview_hash).toBe('new');
  });

  it('reuses the created dataset after preview failure and the request ID after an unknown submit outcome', async () => {
    const store = prepared();
    vi.mocked(api.previewExperiment).mockRejectedValueOnce(new Error('preview offline')).mockResolvedValue(preview);
    expect(await store.start()).toBeNull();
    expect(store.selectedDatasetIds).toEqual([ID]);
    vi.mocked(api.createExperiment).mockRejectedValueOnce(new Error('response lost')).mockResolvedValue(group);
    expect(await store.start()).toBeNull();
    const request = vi.mocked(api.createExperiment).mock.calls[0][0];
    expect(await store.start()).toBe(ID);
    expect(api.createManagedDatasets).toHaveBeenCalledTimes(1);
    expect(api.previewExperiment).toHaveBeenCalledTimes(2);
    expect(vi.mocked(api.createExperiment).mock.calls[1][0]).toEqual(request);
  });

  it('locks a double click to one startup and blocks invalid existing data', async () => {
    const store = prepared();
    const first = store.start();
    expect(await store.start()).toBeNull();
    await first;
    expect(api.createExperiment).toHaveBeenCalledTimes(1);
    store.selectDataset(ID);
    store.knownDatasets[ID].item_count = 1;
    expect(store.submitReason).toContain('100');
    expect(await store.start()).toBeNull();
  });

  it('restores an explicitly empty draft without silently replacing user choices', async () => {
    localStorage.setItem(
      'ngcc-benchmark-f01-draft',
      JSON.stringify({ source: 'auto', signatures: [], keys: [], datasets: [] })
    );
    const store = usePqcExperimentStore();
    await store.initializeSettings();
    expect(store.selectedSignatures).toEqual([]);
    expect(store.selectedKeyEstablishmentIds).toEqual([]);
    expect(api.createExperiment).not.toHaveBeenCalled();
  });

  it('keeps inaccessible selections and does not create experiments when reading old history', async () => {
    const store = existing();
    await store.openGroup(ID);
    vi.mocked(api.fetchExperimentOptions).mockResolvedValue({ ...options, signatures: [] });
    await store.loadOptions();
    expect(store.selectedSignatures).toEqual([SIG]);
    expect(store.submitReason).toContain('签名');
    expect(api.createExperiment).not.toHaveBeenCalled();
  });
});
