import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { nextTick } from 'vue';
import { flushPromises, mount } from '@vue/test-utils';
import * as api from '@/service/pqc/benchmark-api';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmPicker from '../AlgorithmPicker.vue';
import NetworkProfileSelector from '../NetworkProfileSelector.vue';
import SettingsPage from '../SettingsPage.vue';
vi.mock('../TlsWorkspaceShell.vue', () => ({ default: { template: '<div><slot /></div>' } }));
vi.mock('@/service/pqc/benchmark-api', () => ({
  options: vi.fn(),
  create: vi.fn(),
  preview: vi.fn(),
  datasets: vi.fn()
}));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));
function catalog(): api.Options {
  return {
    tls_backends: [{ id: 'oqs-reference', label: 'OpenSSL + OQS', available: true }],
    signatures: [
      {
        id: 'auth-nist-mldsa65',
        label: 'ML-DSA-65',
        family: 'ML-DSA',
        parameter_set: '65',
        collection: 'NIST',
        implementation_source: 'native',
        implementation_version: 'OpenSSL 3.5.9',
        algorithm_standard: 'FIPS 204',
        available: true,
        security_level: 3
      },
      { id: 'classic', label: 'ECDSA', collection: '经典', available: true, modes: ['hybrid'], security_level: null },
      {
        id: 'notice',
        label: 'NGCC warning',
        family: 'NGCC',
        collection: 'NGCC',
        available: true,
        runtime_issue: 'last run failed',
        security_level: null,
        uses_iccs: true,
        security_bits: 128,
        quantum_security_bits: 80,
        security_strengths: [{ model: 'Core-Q', quantum_bits: 187.5 }],
        hash_backend: 'SHA3'
      },
      { id: 'unknown', label: 'Unclassified', available: true }
    ],
    key_establishments: [
      {
        id: 'ke-nist-mlkem768',
        label: 'ML-KEM-768',
        collection: 'NIST',
        available: true,
        classical_groups: ['x25519', 'p256'],
        security_level: 3
      }
    ],
    tls_authentications: [],
    network_profiles: [
      {
        id: 'local',
        label: 'Local',
        available: true,
        delay_ms_per_direction: 0,
        rate_mbit_per_direction: null,
        loss_percent_per_direction: 0
      },
      { id: 'custom', label: 'Custom', available: true }
    ],
    limits: { repeats: 1000, repetitions: 100 }
  };
}
async function ready() {
  const store = usePqcExperimentStore();
  await store.initializeSettings();
  return store;
}
beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  setActivePinia(createPinia());
  vi.mocked(api.options).mockResolvedValue(catalog());
});
describe('TLS settings catalog and draft semantics', () => {
  it('retains selections on a backend switch and applies only the chosen verified preset', async () => {
    const data = catalog();
    const choices = (ids: string[]): api.Choice[] =>
      ids.map(id => ({ id, label: id, available: true, modes: ['pure_pqc'] }));
    data.tls_backends!.push({
      id: 'tongsuo',
      label: 'Tongsuo TLS',
      available: true,
      modes: ['pure_pqc'],
      key_establishments: [...data.key_establishments, ...choices(['k1', 'k2'])],
      tls_authentications: [...data.signatures, ...choices(['s1', 's2'])],
      verified_pairs: [
        { key_establishment_id: 'k1', tls_authentication_id: 's1' },
        { key_establishment_id: 'k2', tls_authentication_id: 's2' }
      ]
    });
    vi.mocked(api.options).mockResolvedValueOnce(data);
    const store = await ready();
    store.selectedNetworkIds = ['custom'];
    const wrapper = mount(SettingsPage);
    await wrapper.get('select[aria-labelledby="backend-label"]').setValue('tongsuo');
    expect(store.draft).toMatchObject({
      tls_mode: 'hybrid',
      key_establishment_ids: ['ke-nist-mlkem768'],
      tls_authentication_ids: ['auth-nist-mldsa65'],
      network_profile_ids: ['custom']
    });
    expect(store.submitReason).toBeNull();
    await wrapper.get('select[aria-label="切换配置方案"]').setValue('0');
    expect(store.draft).toMatchObject({
      tls_backend_id: 'tongsuo',
      tls_mode: 'pure_pqc',
      classical_group: null,
      key_establishment_ids: ['k1'],
      tls_authentication_ids: ['s1'],
      network_profile_ids: ['local']
    });
    expect(store.submitReason).toBeNull();
    expect(store.networkChoices.find(item => item.id === 'custom')?.available).toBe(true);
    store.selectedAuthenticationIds = ['s2'];
    expect(store.submitReason).toBeNull();
    store.selectedKeyEstablishmentIds = ['k2'];
    expect(store.submitReason).toBeNull();
    wrapper.unmount();
  });
  it('keeps cross-mode choices and flags only missing directory items', async () => {
    const store = await ready();
    store.selectedAuthenticationIds.push('classic', 'gone');
    store.tlsMode = 'pure_pqc';
    await nextTick();
    expect(store.selectedAuthenticationIds).toEqual(['auth-nist-mldsa65', 'classic', 'gone']);
    expect(store.caseCount).toBe(3);
    expect(store.invalidSelections.map(item => item.id)).toEqual(['gone']);
    expect(store.draft.classical_group).toBeNull();
    store.tlsMode = 'hybrid';
    expect(store.invalidSelections.map(item => item.id)).toEqual(['gone']);
    store.removeInvalidSelections();
    expect(store.selectedAuthenticationIds).toEqual(['auth-nist-mldsa65', 'classic']);
  });
  it('keeps availability diagnostics and old security settings from blocking combinations', async () => {
    const store = await ready();
    store.selectedAuthenticationIds = ['notice', 'classic'];
    expect(store.submitReason).toBeNull();
    expect(store.runtimeNotices).toHaveLength(1);
    store.securityLevel = 2;
    expect(store.invalidSelections).toEqual([]);
    expect(store.runtimeNotices).toHaveLength(1);
    store.selectedAuthenticationIds = ['auth-nist-mldsa65'];
    store.securityLevel = 5;
    expect(store.submitReason).toBeNull();
    store.securityLevel = 0;
    store.classicalGroup = 'p384';
    expect(store.submitReason).toBeNull();
  });
  it('keeps the selected network when changing the test method and accepts more than 200 cases', async () => {
    const data = catalog();
    data.workload_limits = { requests: 2_000_000, deadline_seconds: 120_000 };
    data.signatures = Array.from({ length: 21 }, (_, index) => ({
      id: `s${index}`,
      label: `s${index}`,
      available: false
    }));
    data.key_establishments = Array.from({ length: 10 }, (_, index) => ({
      id: `k${index}`,
      label: `k${index}`,
      available: true
    }));
    vi.mocked(api.options).mockResolvedValueOnce(data);
    const store = await ready();
    store.selectedAuthenticationIds = data.signatures.map(item => item.id);
    store.selectedKeyEstablishmentIds = data.key_establishments.map(item => item.id);
    store.selectedNetworkIds = ['custom'];
    store.repetitions = 1;
    store.setTransfer({
      item_bytes: 1,
      request_count: 1,
      items_per_request: 1,
      connection_policy: 'fresh',
      pool_size: 1
    });
    expect(store.caseCount).toBe(210);
    expect(store.selectedNetworkIds).toEqual(['custom']);
    expect(store.submitReason).toBeNull();
  });
  it('blocks refresh and failed refresh, retains catalog and draft, and recovers without resetting empty selections', async () => {
    const store = await ready();
    store.selectedAuthenticationIds = [];
    let reject!: (error: Error) => void;
    vi.mocked(api.options).mockImplementationOnce(
      () =>
        new Promise((_resolve, fail) => {
          reject = fail;
        })
    );
    const refreshing = store.initializeSettings(true);
    expect(store.submitReason).toContain('正在读取');
    expect(await store.start()).toBeNull();
    reject(new Error('offline'));
    await refreshing;
    expect(store.options).not.toBeNull();
    expect(store.optionsError).toBe('offline');
    expect(store.settingsError).toBeNull();
    expect(store.submitReason).toContain('上次目录');
    await store.initializeSettings(true);
    expect(store.optionsError).toBeNull();
    expect(store.selectedAuthenticationIds).toEqual([]);
    expect(api.create).not.toHaveBeenCalled();
  });
  it('keeps create failures separate from catalog failures and refreshes only by GET', async () => {
    const store = await ready();
    vi.mocked(api.create).mockRejectedValueOnce(new Error('creation failed'));
    await store.start();
    await store.initializeSettings(true);
    expect(store.settingsError).toBe('creation failed');
    expect(store.optionsError).toBeNull();
    expect(api.preview).not.toHaveBeenCalled();
    expect(api.datasets).not.toHaveBeenCalled();
  });
  it('reports exact overflow and intersects server repetitions with model range', async () => {
    const store = await ready();
    store.selectedAuthenticationIds = Array.from({ length: 8 }, (_, index) => `s${index}`);
    store.selectedKeyEstablishmentIds = Array.from({ length: 3 }, (_, index) => `k${index}`);
    store.selectedNetworkIds = ['local', 'custom', 'missing'];
    store.repetitions = 20;
    expect(store.caseCount).toBe(72);
    expect(store.submitReason).toContain('超出440次');
    store.options!.limits.repetitions = 10;
    expect(store.submitReason).toContain('1至10');
    store.options!.limits = undefined as unknown as api.Options['limits'];
    expect(store.submitReason).toContain('限额');
  });
  it('does not label an unhydrated restored dataset inaccessible or fetch details', async () => {
    const store = await ready();
    store.selectDataset('restored-id');
    expect(store.datasetDescription).toContain('开始时检查');
    expect(store.submitReason).toBeNull();
    store.knownDatasets['restored-id'] = { item_count: 99, display_name: 'Invalid' } as api.Dataset;
    expect(store.submitReason).toMatch(/100\s*条/);
    expect(api.datasets).not.toHaveBeenCalled();
  });
});
describe('TLS settings controls', () => {
  it('does not declare restored IDs removed before the first catalog has loaded', () => {
    const store = usePqcExperimentStore();
    store.selectedAuthenticationIds = ['restored-signature'];
    store.optionsLoading = true;
    const wrapper = mount(AlgorithmPicker);
    expect(wrapper.text()).toContain('目录读取中');
    expect(wrapper.text()).not.toContain('目录项已失效');
    wrapper.unmount();
  });
  it('combines category, global ID search and selected-only without changing choices; bulk add affects visible compatible results', async () => {
    const store = await ready();
    const wrapper = mount(AlgorithmPicker);
    const panel = wrapper.get('[data-testid="pqc-signature-cards"]');
    expect(panel.findAll('.family-toggle')).toHaveLength(4);
    expect(panel.text()).toContain('OpenSSL 3.5.9');
    expect(panel.text()).toContain('TLS 库原生实现');
    expect(panel.text()).toContain('FIPS 204');
    const query = panel.get('input[type="search"]');
    await query.setValue('NOTICE');
    expect(panel.findAll('.parameter-label')).toHaveLength(1);
    expect(panel.text()).toContain('128 bit');
    expect(panel.text()).toContain('量子 80 bit');
    expect(panel.text()).toContain('187.5 bit');
    expect(panel.text()).not.toMatch(/声明|保守映射|安全强度依据|NIST 认证/);
    expect(panel.text()).toContain('ICCS');
    expect(panel.text()).toContain('SHA3');
    await panel.get('.selection-tools button').trigger('click');
    expect(store.selectedAuthenticationIds).toEqual(['auth-nist-mldsa65', 'notice']);
    await panel.get('.selection-tools button').trigger('click');
    expect(store.selectedAuthenticationIds).toHaveLength(2);
    await query.setValue('unmatched');
    expect(panel.text()).toContain('未找到');
    expect(panel.get('.algorithm-selected').text()).toContain('ML-DSA-65');
    await panel.get('.algorithm-selected button').trigger('click');
    expect(store.selectedAuthenticationIds).toHaveLength(1);
    await query.setValue('');
    await panel.get('.only-selected input').setValue(true);
    expect(panel.findAll('.parameter-label')).toHaveLength(1);
    await panel.findAll('.algorithm-categories button')[1].trigger('click');
    expect(panel.findAll('.parameter-label')).toHaveLength(0);
    expect(store.selectedAuthenticationIds).toEqual(['notice']);
    wrapper.unmount();
  });
  it('keeps checked cross-mode inputs removable and missing IDs visible outside filters', async () => {
    const store = await ready();
    store.selectedAuthenticationIds = ['classic', 'missing'];
    store.tlsMode = 'pure_pqc';
    const wrapper = mount(AlgorithmPicker);
    const input = wrapper.get('[data-testid="pqc-signature-cards"] .parameter-row.selected input');
    expect(input.attributes('disabled')).toBeUndefined();
    await input.setValue(false);
    expect(store.selectedAuthenticationIds).toEqual(['missing']);
    expect(wrapper.text()).toContain('目录项已失效');
    store.starting = true;
    await flushPromises();
    expect(wrapper.get('.selection-chip').attributes('disabled')).toBeDefined();
    wrapper.unmount();
  });
  it('uses network metadata and distinguishes unlimited from missing bandwidth', async () => {
    await ready();
    const wrapper = mount(NetworkProfileSelector);
    const cards = wrapper.findAll('.network-card');
    expect(cards[0].text()).toContain('不限速');
    expect(cards[0].text()).toContain('0%');
    expect(cards[1].text()).toContain('带宽参数未提供');
    expect(cards[1].text()).not.toContain('10 Mbit/s');
    wrapper.unmount();
  });
});
