import { beforeEach, describe, expect, it, vi } from 'vitest';
import { webcrypto } from 'node:crypto';
import { effectScope } from 'vue';
import { createPinia, setActivePinia } from 'pinia';
import * as api from '@/service/pqc/benchmark-api';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import { useBusinessDraft } from '../useBusinessDraft';
import { decodeRaw, defaultDraft, encodeRaw, generatePayloads, rawBytes } from '../payload';
import { datasetDigest } from '../digest';
vi.mock('@/service/pqc/benchmark-api', () => ({ createFixedDataset: vi.fn(), dataset: vi.fn() }));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));
const metadata: api.Dataset = {
  dataset_id: 'server-id',
  display_name: '保存的样本',
  item_count: 100,
  workload_profile_id: 'payment-batch-v1',
  raw_bytes: 102400,
  generator_version: 'encoded-1',
  seed: null,
  dataset_digest: 'server-digest',
  created_at: '2026-11-05T00:00:00Z',
  deleted_at: null
};
function setup() {
  const scope = effectScope(),
    business = scope.run(useBusinessDraft)!;
  const store = usePqcExperimentStore();
  Object.assign(store, {
    tlsMode: 'pure_pqc',
    tlsBackendId: 'user-backend',
    securityLevel: 3,
    classicalGroup: 'p256',
    selectedAuthenticationIds: ['user-signature'],
    selectedKeyEstablishmentIds: ['user-kem'],
    selectedNetworkIds: ['local', 'limited'],
    repetitions: 7
  });
  const tls = () => ({
    mode: store.tlsMode,
    backend: store.tlsBackendId,
    level: store.securityLevel,
    group: store.classicalGroup,
    auth: [...store.selectedAuthenticationIds],
    kem: [...store.selectedKeyEstablishmentIds]
  });
  return { business, store, scope, tls, before: tls() };
}
describe('Dataset integration and TLS separation', () => {
  beforeEach(() => {
    vi.stubGlobal('crypto', webcrypto);
    localStorage.clear();
    setActivePinia(createPinia());
    vi.resetAllMocks();
  });
  it('preserves scene drafts and all shared communication / algorithm selections', () => {
    const { business: b, store, scope, tls, before } = setup();
    b.draft.value.origin = '我的合成企业';
    b.switchScene('clearing');
    b.switchScene('risk');
    b.switchScene('payment');
    expect(b.draft.value.origin).toBe('我的合成企业');
    expect(store.selectedNetworkIds).toEqual(['local', 'limited']);
    expect(store.repetitions).toBe(7);
    expect(tls()).toEqual(before);
    scope.stop();
  });
  it('saves real encoded messages once, selects the returned ID, and never extends the TLS draft', async () => {
    vi.mocked(api.createFixedDataset).mockResolvedValue(metadata);
    const { business: b, store, scope, tls, before } = setup();
    const raw = [...b.raws.value];
    expect(await b.save()).toBe(true);
    expect(await b.save()).toBe(true);
    expect(api.createFixedDataset).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.createFixedDataset).mock.calls[0]![1]!.map(decodeRaw)).toEqual(raw);
    expect(store.draft.spec_version).toBe('bench-4');
    expect(store.draft.workload_profile_id).toBe('payment-batch-v1');
    expect(store.draft.dataset).toEqual({ source: 'existing', dataset_id: 'server-id' });
    expect(store.draft.network_profile_ids).toEqual(['local', 'limited']);
    expect(store.draft.repetitions).toBe(7);
    expect(store.draft).not.toHaveProperty('scenario_id');
    expect(tls()).toEqual(before);
    b.edit();
    expect(store.datasetSource).toBe('auto');
    expect(b.saved.value).toBeNull();
    scope.stop();
  });
  it('reads all original pages before selecting, without regenerating server bytes', async () => {
    const raws = generatePayloads('clearing', defaultDraft('clearing', 999)).raws;
    const checksum = await datasetDigest(
      raws.map(raw => new TextEncoder().encode(raw)),
      'clearing-exchange-v1'
    );
    vi.mocked(api.dataset).mockImplementation(async (_id, page = 1) => ({
      metadata: {
        ...metadata,
        item_count: 1000,
        workload_profile_id: 'clearing-exchange-v1',
        dataset_digest: checksum
      },
      total: 1000,
      page,
      page_size: 20,
      items: raws.slice((page - 1) * 20, page * 20).map((raw, i) => ({
        item_index: (page - 1) * 20 + i + 1,
        raw_bytes: rawBytes(raw),
        payload_b64: encodeRaw(raw)
      }))
    }));
    const { business: b, store, scope, tls, before } = setup();
    expect(await b.useDataset('server-id')).toBe(true);
    expect(api.dataset).toHaveBeenCalledTimes(50);
    expect(b.scene.value).toBe('clearing');
    expect(b.raws.value).toEqual(raws);
    expect(store.selectedDatasetIds).toEqual(['server-id']);
    expect(tls()).toEqual(before);
    expect(store.repetitions).toBe(7);
    scope.stop();
  });
  it('keeps generic and binary datasets original and displays their actual byte sizes', async () => {
    vi.mocked(api.dataset).mockResolvedValue({
      metadata: {
        ...metadata,
        workload_profile_id: undefined,
        dataset_digest: await datasetDigest(Array.from({ length: 100 }, () => new Uint8Array([255, 0])))
      },
      page: 1,
      page_size: 100,
      total: 100,
      items: Array.from({ length: 100 }, (_, i) => ({ item_index: i + 1, raw_bytes: 2, payload_b64: '/wA=' }))
    });
    const { business: b, scope } = setup();
    expect(await b.useDataset('server-id')).toBe(true);
    expect(b.saved.value?.items[0]).toBe('/wA=');
    expect(b.sizes.value[0]).toBe(2);
    expect(b.raws.value[0]).toContain('非 UTF-8');
    scope.stop();
  });
  it('does not substitute random data on API failure; invalid inputs do not save', async () => {
    vi.mocked(api.createFixedDataset).mockRejectedValue(new Error('Dataset API unavailable'));
    const { business: b, store, scope } = setup();
    expect(await b.save()).toBe(false);
    expect(b.error.value).toBe('Dataset API unavailable');
    expect(store.selectedDatasetIds).toEqual([]);
    store.repetitions = 101;
    expect(await b.save()).toBe(false);
    expect(api.createFixedDataset).toHaveBeenCalledTimes(1);
    vi.mocked(api.dataset).mockRejectedValue(new Error('read failed'));
    expect(await b.useDataset('other')).toBe(false);
    expect(store.selectedDatasetIds).toEqual([]);
    scope.stop();
  });
  it('blocks handoff of an unread restored selection until explicit new draft selection', async () => {
    const { business: b, store, scope } = setup();
    store.selectDataset('missing');
    vi.mocked(api.dataset).mockRejectedValue(new Error('not found'));
    expect(await b.useDataset('missing')).toBe(false);
    expect(b.unresolved.value).toBe(true);
    expect(await b.save()).toBe(false);
    expect(api.createFixedDataset).not.toHaveBeenCalled();
    b.edit();
    expect(b.unresolved.value).toBe(false);
    expect(store.selectedDatasetIds).toEqual([]);
    scope.stop();
  });
});
