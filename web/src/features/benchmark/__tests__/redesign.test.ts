import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount, shallowMount } from '@vue/test-utils';
import type { Case, Options } from '@/service/pqc/benchmark-api';
import { benchmarkMatrix, benchmarkValue } from '@/service/pqc/benchmark-analysis';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmPicker from '../AlgorithmPicker.vue';
import BenchmarkComparison from '../BenchmarkComparison.vue';
import BenchmarkResults from '../BenchmarkResults.vue';
import SampleDetails from '../SampleDetails.vue';

vi.mock('@/service/pqc/benchmark-api', () => ({ preview: vi.fn() }));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));
vi.mock('../MetricChart.vue', () => ({ default: { template: '<div />' } }));

function row(id = 'one'): Case {
  return {
    case_id: id,
    signature: { algorithm_id: 'ml-dsa', parameter_set_id: '65', implementation_id: 'ref' },
    key_establishment_id: 'x25519',
    tls_authentication_id: 'ecdsa',
    network_profile_id: 'local',
    topology: 'netns',
    relative_elapsed: null,
    relative_elapsed_reason: null,
    tls_profile: {},
    summary: {
      metrics: {
        online_elapsed_ms: { count: 5, p50: 0, p95: 3, small_sample: true, unit: 'ms', scope: 'success', reason: null }
      },
      success_rate_denominator: 5,
      throughput_reason: null,
      planned_repeats: 5,
      started_repeats: 5,
      success: 5,
      failed: 0,
      timeout: 0,
      cancelled: 0,
      not_run: 0,
      confirmed_count: 500,
      success_rate: 1,
      confirmed_throughput: 100
    }
  };
}

describe('bench-1 adaptation of the GitHub UI', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    usePqcExperimentStore().activateReadOnly();
  });

  it('keeps authentication, network and topology distinct and retains repeated cases in the matrix', () => {
    const items = [
      row(),
      { ...row('auth'), tls_authentication_id: 'mldsa' },
      { ...row('net'), network_profile_id: 'delay20' },
      { ...row('topology'), topology: 'host' },
      row('duplicate')
    ];
    const matrix = benchmarkMatrix(items);
    expect(matrix.columns).toHaveLength(4);
    expect(matrix.rows).toHaveLength(1);
    expect(matrix.rows[0].cells[0].map(item => item.case_id)).toEqual(['one', 'duplicate']);
  });

  it('distinguishes zero, missing samples, non-finite values and exact large integer timings', () => {
    const item = row();
    expect(benchmarkValue(item, 'online_elapsed_ms', 'p50')).toBe(0);
    expect(benchmarkValue(item, 'online_elapsed_ms', 'p95')).toBe(3);
    item.summary.metrics.online_elapsed_ms.count = 0;
    expect(benchmarkValue(item, 'online_elapsed_ms', 'p50')).toBeNull();
    item.summary.metrics.online_elapsed_ms.count = 1;
    for (const input of [null, Infinity, NaN, -1, '9007199254740993']) {
      item.summary.metrics.online_elapsed_ms.p50 = input;
      expect(benchmarkValue(item, 'online_elapsed_ms', 'p50')).toBeNull();
    }
    item.summary.metrics.sign_compute_ns = {
      ...item.summary.metrics.online_elapsed_ms,
      p50: '123456',
      p95: '9007199254740993'
    };
    expect(benchmarkValue(item, 'sign_compute_ns', 'p50')).toBe(123456);
    expect(benchmarkValue(item, 'sign_compute_ns', 'p95')).toBeNull();
    expect(item.summary.metrics.sign_compute_ns.p95).toBe('9007199254740993');
  });

  it('opens details from a heatmap cell even when its observation is missing', async () => {
    const item = row();
    item.summary.metrics.online_elapsed_ms.p50 = null;
    const wrapper = shallowMount(BenchmarkComparison, {
      props: { rows: [item] },
      global: { stubs: { NRadioGroup: true, NRadioButton: true, NCheckbox: true, NSelect: true, NEmpty: true } }
    });
    const cell = wrapper.get('[data-case-id="one"]');
    expect(cell.text()).toContain('—');
    await cell.trigger('click');
    expect(wrapper.emitted('select')).toEqual([['one']]);
    wrapper.unmount();
  });

  it('renders all signature cards and preserves selections hidden by search', async () => {
    const store = usePqcExperimentStore();
    store.options = {
      signatures: Array.from({ length: 8 }, (_, index) => ({
        selection: { ...row().signature, parameter_set_id: String(index) },
        capability: { available: index !== 7, reason_code: 'UNAVAILABLE' },
        security_classification: { classification_id: 'cat3', label: 'Category 3' }
      })),
      key_establishments: [],
      tls_authentications: [],
      network_profiles: []
    } as unknown as Options;
    store.selectedSignatures = [store.options.signatures[0].selection];
    const wrapper = shallowMount(AlgorithmPicker, {
      global: { stubs: { NInput: true, NSelect: true, NCheckbox: true, NButton: true, NTag: true, NEmpty: true } }
    });
    expect(wrapper.findAll('.signature-option')).toHaveLength(8);
    wrapper.findComponent({ name: 'NInput' }).vm.$emit('update:value', 'no-match');
    await flushPromises();
    expect(wrapper.findAll('.signature-option')).toHaveLength(0);
    expect(store.selectedSignatures).toHaveLength(1);
    expect(wrapper.findAll('[data-testid="pqc-signature-cards"] n-tag-stub')).toHaveLength(1);
    wrapper.unmount();
  });

  it('connects the default results comparison to the existing sample API without creating experiments', async () => {
    const store = usePqcExperimentStore();
    store.group = {
      group_id: 'group',
      cases: [row(), { ...row('delayed'), network_profile_id: 'delay20' }],
      config: {}
    } as typeof store.group;
    const open = vi.spyOn(store, 'openGroup').mockResolvedValue();
    const start = vi.spyOn(store, 'start');
    const slot = { template: '<div><slot /></div>' };
    const wrapper = mount(BenchmarkResults, {
      global: {
        stubs: {
          BenchmarkComparison: true,
          SampleDetails: true,
          MetricChart: true,
          NTabs: slot,
          NTabPane: slot,
          NTable: slot,
          NSelect: true,
          NButton: true,
          NPagination: true,
          NCollapse: true,
          NCollapseItem: true,
          NAlert: true
        }
      }
    });
    wrapper
      .findAllComponents({ name: 'NSelect' })
      .find(item => item.attributes('aria-label') === '筛选网络')!
      .vm.$emit('update:value', ['local']);
    await flushPromises();
    expect(
      wrapper
        .findComponent(BenchmarkComparison)
        .props('rows')
        .map((item: Case) => item.case_id)
    ).toEqual(['one']);
    wrapper.findComponent(BenchmarkComparison).vm.$emit('select', 'one');
    await flushPromises();
    expect(store.sampleCaseId).toBe('one');
    expect(open).toHaveBeenCalledExactlyOnceWith('group');
    expect(start).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('shows exact timing strings in details and resets local filters when paging', async () => {
    const wrapper = mount(SampleDetails, {
      props: {
        items: [
          { request_id: 'a', case_id: 'one', status: 'success', repeat_index: 1, sign_compute_ns: '9007199254740993' }
        ]
      },
      global: {
        stubs: {
          NTable: { template: '<table><slot /></table>' },
          NInput: true,
          NSelect: true,
          NTag: true,
          NEmpty: true
        }
      }
    });
    expect(wrapper.text()).toContain('9007199254740993');
    wrapper.findComponent({ name: 'NInput' }).vm.$emit('update:value', 'no-match');
    await flushPromises();
    expect(wrapper.findAll('tbody tr')).toHaveLength(0);
    await wrapper.setProps({ items: [{ request_id: 'b', case_id: 'two', status: 'timeout', repeat_index: 2 }] });
    expect(wrapper.findAll('tbody tr')).toHaveLength(1);
    wrapper.unmount();
  });
  it('sorts chart values without losing zeroes or changing case identities', async () => {
    const high = row('high');
    high.summary.metrics.online_elapsed_ms.p50 = 20;
    const wrapper = shallowMount(BenchmarkComparison, {
      props: { rows: [high, row('zero')] },
      global: {
        stubs: {
          NRadioGroup: true,
          NRadioButton: true,
          NCheckbox: true,
          NSelect: true,
          NEmpty: true,
          ExperimentChart: { name: 'ComparisonChart', props: ['rows'], template: '<div />' }
        }
      }
    });
    wrapper.findComponent({ name: 'NRadioGroup' }).vm.$emit('update:value', 'bar');
    await flushPromises();
    wrapper
      .findAllComponents({ name: 'NSelect' })
      .find(item => item.attributes('aria-label') === '图表排序')!
      .vm.$emit('update:value', 'ascending');
    await flushPromises();
    expect(
      wrapper
        .findComponent({ name: 'ComparisonChart' })
        .props('rows')
        .map((item: { id: string }) => item.id)
    ).toEqual(['zero', 'high']);
    wrapper.unmount();
  });
  it('reuses the exact group dataset and choices without creating an experiment', () => {
    const store = usePqcExperimentStore();
    const start = vi.spyOn(store, 'start');
    store.group = {
      group_id: 'old',
      config: {
        dataset: { dataset_id: 'exact-data', item_count: 100, deleted_at: null },
        draft: {
          message_signatures: [row().signature],
          key_establishment_ids: ['ke'],
          tls_authentication_ids: ['auth'],
          network_profile_ids: ['delay20'],
          repetitions: 7
        }
      }
    } as typeof store.group;
    store.reuseGroup();
    expect(store.selectedDatasetIds).toEqual(['exact-data']);
    expect(store.datasetSource).toBe('existing');
    expect(store.repetitions).toBe(7);
    expect(store.selectedNetworkIds).toEqual(['delay20']);
    expect(store.businessConfirmed).toBe(false);
    expect(store.selectedSignatures[0]).not.toBe(store.group!.config.draft.message_signatures[0]);
    expect(start).not.toHaveBeenCalled();
  });
});
