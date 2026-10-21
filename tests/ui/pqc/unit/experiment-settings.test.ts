import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import type { DatasetSummary, ExperimentGroupSummary, ExperimentOptions, ExperimentPreview, ExperimentResultEntry } from '@/service/pqc/generated/contracts';
import { usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';
import { comparisonLabel } from '@/service/pqc/experiment-comparison';
import * as api from '@/service/pqc/api';

vi.mock('@/service/pqc/api', () => ({ fetchExperimentOptions: vi.fn(), fetchDatasets: vi.fn(), createManagedDatasets: vi.fn(), fetchDatasetSummary: vi.fn(), deleteDataset: vi.fn(), previewExperiment: vi.fn(), createExperiment: vi.fn(), fetchExperiment: vi.fn(), fetchExperimentResults: vi.fn(), fetchExperiments: vi.fn(), cancelExperiment: vi.fn(), isExperimentChild:vi.fn(), PqcControlError: class extends Error {} }));
const ID = '11111111-1111-4111-8111-111111111111';
const SIG = { algorithm_id: 'ml-dsa', parameter_set_id: '65', implementation_id: 'liboqs-auto' };
const dataset = { dataset_id: ID, display_name: '合成批次', item_count: 100, state: 'FROZEN', dataset_digest: 'a'.repeat(64), deleted_at: null } as DatasetSummary;
const options = { limits: { cases: 200, datasets: 20, item_executions: 100000 }, catalog_revision: 'c'.repeat(64), signatures: [{ selection: SIG, capability: { available: true } }], key_establishments: [{ key_establishment_id: 'ke-classical-x25519', available: true }], scenarios: [{ id: 'normal', available: true }] } as ExperimentOptions;
const group = { experiment_id: ID, case_count: 36, status: 'COMPLETED', selection_snapshot: { control_contract_version: '1.1.0', dataset_ids: [ID], signatures: [SIG], key_establishment_ids: ['ke-classical-x25519'], scenarios: ['normal'] } } as ExperimentGroupSummary;

function prepared() {
  const store = usePqcExperimentStore();
  store.options = structuredClone(options); store.knownDatasets[ID] = structuredClone(dataset);
  store.datasetSource = 'existing'; store.selectedDatasetIds = [ID]; store.selectedSignatures = [SIG]; store.selectedKeyEstablishmentIds = ['ke-classical-x25519'];
  store.preview = { can_execute: true, preview_hash: 'b'.repeat(64) } as ExperimentPreview;
  return store;
}

describe('persistent experiment settings and request isolation', () => {
  beforeEach(() => { vi.useFakeTimers(); setActivePinia(createPinia()); vi.clearAllMocks();
    vi.mocked(api.fetchExperiment).mockResolvedValue(group);
    vi.mocked(api.fetchExperimentResults).mockResolvedValue({ page: 1, page_size: 20, total: 36, items: [] });
    vi.mocked(api.fetchExperiments).mockResolvedValue({ page: 1, page_size: 20, total: 1, items: [group] });
    vi.mocked(api.fetchDatasets).mockResolvedValue({ page: 1, page_size: 20, total: 1, items: [dataset] });
  });
  afterEach(() => { usePqcExperimentStore().release(); vi.useRealTimers(); });

  it('starts with no implicit signature or KEM selection and normal scenario only', () => {
    const store = usePqcExperimentStore(); expect(store.selectedSignatures).toEqual([]); expect(store.selectedKeyEstablishmentIds).toEqual([]); expect(store.selectedScenarios).toEqual(['normal']);
  });
  it('retains the same group request key after a lost response, and submits only once while pending', async () => {
    const store = prepared(); vi.mocked(api.createExperiment).mockRejectedValueOnce(new Error('network lost')).mockResolvedValue(group);
    await store.submit(); const first = vi.mocked(api.createExperiment).mock.calls[0][0];
    const request = store.submit(); await store.submit(); await request;
    expect(api.createExperiment).toHaveBeenCalledTimes(2); expect(vi.mocked(api.createExperiment).mock.calls[1][0].client_request_id).toBe(first.client_request_id);
  });
  it('restoring a group and opening its results cannot overwrite editable settings or create tasks', async () => {
    const store = prepared(); const before = structuredClone(store.selection); await store.openGroup(ID);
    expect(store.selection).toEqual(before); expect(api.createExperiment).not.toHaveBeenCalled(); expect(api.previewExperiment).not.toHaveBeenCalled();
  });
  it('keeps cross-page dataset selection and separates viewing from selection', async () => {
    const store = prepared(); vi.mocked(api.fetchDatasets).mockResolvedValue({ page: 2, page_size: 20, total: 21, items: [] });
    store.previewDatasetId = 'other'; await store.loadDatasets(2); expect(store.selectedDatasetIds).toEqual([ID]); expect(store.previewDatasetId).toBe('other');
  });
  it('keeps unavailable selected leaves and prevents a partial submission', async () => {
    const store = prepared(); vi.mocked(api.fetchExperimentOptions).mockResolvedValue({ ...options, signatures: [] }); await store.loadOptions();
    expect(store.selectedSignatures).toEqual([SIG]); expect(store.invalidSelection).toContain('签名'); expect(await store.submit()).toBeNull(); expect(api.createExperiment).not.toHaveBeenCalled();
  });
  it('invalidates preview after a settings change', () => { const store = prepared(); store.selectedScenarios = []; expect(store.preview).toBeNull(); });
  it('reads all 36 Case rows through pagination without consulting the recent Run list', async () => {
    const store = prepared(); vi.mocked(api.fetchExperimentResults).mockImplementation(async (_id,page) => ({ page, page_size: 20, total: 36, items: Array.from({length: page === 1 ? 20 : 16},(_,index) => ({ ordinal: (page-1)*20+index+1 })) as ExperimentResultEntry[] }));
    await store.openGroup(ID); expect(store.results?.items).toHaveLength(20); await store.setResultPage(2); expect(store.results?.items).toHaveLength(16); expect(store.results?.items.at(-1)?.ordinal).toBe(36);
  });
  it('shares an active group read with child membership checks', async () => {
    const store=prepared();
    let resolve!: (value: {page:number;page_size:number;total:number;items:ExperimentResultEntry[]})=>void;
    vi.mocked(api.fetchExperimentResults).mockImplementation(()=>new Promise(done=>{resolve=done;}));
    const opening=store.openGroup(ID);
    const membership=store.isChild(ID,ID);
    const refresh=store.refreshGroup();
    resolve({page:1,page_size:20,total:1,items:[{planned_run_id:ID,run_materialized:true} as ExperimentResultEntry]});
    await Promise.all([opening,refresh]);
    expect(await membership).toBe(true); expect(api.fetchExperimentResults).toHaveBeenCalledTimes(1); expect(api.isExperimentChild).not.toHaveBeenCalled();
  });
  it('aborts a pending child-membership page lookup when leaving the view', async () => {
    const store=prepared();
    let observed:AbortSignal|undefined;
    vi.mocked(api.isExperimentChild).mockImplementation((_group,_run,options)=>new Promise((_resolve,reject)=>{
      observed=options?.signal; observed?.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')));
    }));
    const checking=store.isChild(ID,ID);
    store.release();
    await expect(checking).rejects.toMatchObject({name:'AbortError'});
    expect(observed?.aborted).toBe(true);
  });
  it('ignores a group response that arrives after leaving the view', async () => {
    const store = prepared(); let resolve!: (value: ExperimentGroupSummary) => void; vi.mocked(api.fetchExperiment).mockImplementation(() => new Promise(done => { resolve = done; }));
    const opening = store.openGroup(ID); store.release(); resolve(group); await opening; expect(store.group).toBeNull();
  });
  it('preserves managed creation identity after network failure and never freezes via the old API', async () => {
    const store = prepared(); vi.mocked(api.createManagedDatasets).mockRejectedValueOnce(new Error('lost')).mockResolvedValue({ control_contract_version: '1.1.0', datasets: [dataset] });
    await store.createBatches([100],''); await store.createBatches([100],''); expect(vi.mocked(api.createManagedDatasets).mock.calls[0][0].client_request_id).toBe(vi.mocked(api.createManagedDatasets).mock.calls[1][0].client_request_id);
  });
  it('does not turn missing results into zero or an algorithm attribution', () => {
    const value = { dataset, scenario: 'normal', result: null } as ExperimentResultEntry;
    expect(comparisonLabel(value,value)).toContain('未完成'); expect(comparisonLabel(value,{...value,dataset:{...dataset,dataset_digest:'b'.repeat(64)}})).toContain('不同批次');
  });

  it('allows a K-only contrast and labels combined changes without blaming one algorithm', () => {
    const configuration = { generator_version: 'g1', packet_size: 100, threads: 1, concurrency: 1, connection_policy: 'fresh_per_packet', connect_timeout_s: 10, packet_timeout_s: 120, run_timeout_s: 600, timing_policy: 'batch-monotonic-v1', tls_profile: { id: 'tls-classical-v1', expected_group: 'X25519', endpoint_ref: 'a', cipher_policy: 'same' } };
    const first = { dataset, scenario: 'normal', signature: { selection: SIG, capability: { binary_sha256: 'same', actual_implementation: 'auto' } }, key_establishment: { key_establishment_id: 'classical' }, result: { state:'COMPLETED',environment_digest: 'same', config: configuration, build_ids: ['same'] } } as unknown as ExperimentResultEntry;
    const second = structuredClone(first); second.key_establishment.key_establishment_id = 'hybrid'; second.result!.config.tls_profile.id = 'tls-hybrid-v1'; second.result!.config.tls_profile.expected_group = 'X25519MLKEM768';
    expect(comparisonLabel(first, second)).toBe('TLS 密钥建立配置对照');
    second.observations_reason_code='PROFILE_MISMATCH'; expect(comparisonLabel(first,second)).toContain('不进行性能对照'); second.observations_reason_code=null;
    second.result!.state='FAILED'; expect(comparisonLabel(first,second)).toContain('结果未完成'); second.result!.state='COMPLETED';
    second.signature.selection.parameter_set_id = '87'; expect(comparisonLabel(first, second)).toContain('组合变化');
    second.result!.environment_digest = 'different'; expect(comparisonLabel(first, second)).toContain('环境或控制条件');
  });
});
