import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount, shallowMount } from '@vue/test-utils';
import type { Case, Options } from '@/service/pqc/benchmark-api';
import { benchmarkMatrix, benchmarkValue } from '@/service/pqc/benchmark-analysis';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import AlgorithmPicker from '../AlgorithmPicker.vue';
import BenchmarkComparison from '../BenchmarkComparison.vue';
import BenchmarkResults from '../BenchmarkResults.vue';
import TlsResultCharts from '../TlsResultCharts.vue';
import SampleDetails from '../SampleDetails.vue';
import ExperimentProgress from '../ExperimentProgress.vue';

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

  it('shows successful progress separately from failed TLS attempts and retains the failure detail', () => {
    const progress = mount(ExperimentProgress, {
      props: {
        status: 'completed_with_failures',
        progress: {
          phase: 'completed_with_failures',
          percent: 100,
          completed_repeats: 100,
          total_repeats: 100,
          attempted_repeats: 101,
          failed_attempts: 1
        }
      }
    });
    expect(progress.text()).toContain('已成功 100 / 100');
    expect(progress.text()).toContain('实际尝试 101');
    expect(progress.text()).toContain('失败尝试 1');
    const detail = mount(SampleDetails, {
      props: {
        items: [
          {
            repeat_index: 1,
            target_repeat_index: 1,
            retry_index: 0,
            status: 'failed',
            case_id: 'case',
            request_id: 'first-attempt',
            error: { error_code: 'TLS_HANDSHAKE_FAILED', message: '签名失败，重新建立 TLS' }
          }
        ]
      },
      global: {
        stubs: {
          NInput: true,
          NSelect: true,
          NTable: { template: '<table><slot /></table>' },
          NTag: { template: '<span><slot /></span>' },
          NEmpty: true
        }
      }
    });
    expect(detail.text()).toContain('签名失败，重新建立 TLS');
    expect(detail.text()).toContain('不计入性能统计');
    progress.unmount();
    detail.unmount();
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

  it('selects signatures and KEM independently and retains choices across categories', async () => {
    const store = usePqcExperimentStore();
    store.options = {
      signatures: Array.from({ length: 8 }, (_, index) => ({
        id: String(index),
        available: index !== 7,
        label: `Algorithm ${index}`,
        collection: index < 4 ? 'NIST' : 'NGCC'
      })),
      key_establishments: [{ id: 'kem', label: 'ML-KEM', collection: 'NIST', available: true }],
      tls_authentications: [],
      network_profiles: []
    } as unknown as Options;
    store.selectedAuthenticationIds = [store.options.signatures[0].id];
    const wrapper = mount(AlgorithmPicker, {
      global: { stubs: { NInput: true, NSelect: true, NCheckbox: true, NButton: true, NTag: true, NEmpty: true } }
    });
    const signatureMenu = wrapper.get('[data-testid="pqc-signature-cards"]');
    expect(signatureMenu.findAll('.family-toggle')).toHaveLength(8);
    await signatureMenu.findAll('.algorithm-categories button')[2].trigger('click');
    await signatureMenu.findAll('.family-toggle')[0].trigger('click');
    expect(store.selectedAuthenticationIds).toHaveLength(1);
    await signatureMenu.findAll('.family-toggle')[0].trigger('click');
    await signatureMenu.findAll('.parameter-label input')[0].setValue(true);
    expect(store.selectedAuthenticationIds).toHaveLength(2);
    await wrapper.get('[data-testid="pqc-kem-menu"] .parameter-label input').setValue(true);
    expect(store.selectedKeyEstablishmentIds).toEqual(['kem']);
    expect(store.selectedAuthenticationIds).toHaveLength(2);
    await signatureMenu.findAll('.algorithm-selected button')[1].trigger('click');
    expect(store.selectedAuthenticationIds).toHaveLength(1);
    expect(signatureMenu.get('.algorithm-selected').text()).toContain('Algorithm 0');
    wrapper.unmount();
  });

  it('connects the default results comparison to the existing sample API without creating experiments', async () => {
    const store = usePqcExperimentStore();
    store.group = {
      group_id: 'group',
      cases: [row(), { ...row('delayed'), network_profile_id: 'delay20' }],
      config: { method: 'tls-benchmark-v1', draft: { sampling_policy: 'successful_repeats' } }
    } as typeof store.group;
    const open = vi.spyOn(store, 'openGroup').mockResolvedValue();
    const start = vi.spyOn(store, 'start');
    const slot = { template: '<div><slot /></div>' };
    const wrapper = mount(BenchmarkResults, {
      global: {
        stubs: {
          TlsResultCharts: true,
          StageAnalysis: true,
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
    const filtersPanel = wrapper.get('#pqc-result-filters');
    expect(filtersPanel.isVisible()).toBe(false);
    await wrapper.get('button[aria-controls="pqc-result-filters"]').trigger('click');
    expect(filtersPanel.isVisible()).toBe(true);
    wrapper
      .findAllComponents({ name: 'NSelect' })
      .find(item => item.attributes('aria-label') === '筛选网络')!
      .vm.$emit('update:value', ['local']);
    await flushPromises();
    expect(
      wrapper
        .findComponent(TlsResultCharts)
        .props('rows')
        .map((item: Case) => item.case_id)
    ).toEqual(['one']);
    wrapper.findComponent(TlsResultCharts).vm.$emit('details', 'one');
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
    const item = row();
    store.group = {
      group_id: 'completed',
      status: 'completed',
      current: null,
      error: null,
      summary: item.summary,
      cases: [item],
      config: {
        method: 'tls-benchmark-v1',
        dataset: {
          dataset_id: 'exact-data',
          display_name: 'Fixture',
          item_count: 100,
          raw_bytes: 25600,
          generator_version: 'fixture',
          seed: null,
          dataset_digest: 'fixture',
          created_at: '2026-01-01T00:00:00Z',
          deleted_at: null
        },
        draft: {
          spec_version: 'tls-benchmark-v1',
          sampling_policy: 'successful_repeats',
          dataset: { source: 'existing', dataset_id: 'exact-data' },
          key_establishment_ids: ['ke'],
          tls_authentication_ids: ['auth'],
          network_profile_ids: ['delay20'],
          repetitions: 7
        }
      }
    };
    store.reuseGroup();
    expect(store.selectedDatasetIds).toEqual(['exact-data']);
    expect(store.datasetSource).toBe('existing');
    expect(store.repetitions).toBe(7);
    expect(store.selectedNetworkIds).toEqual(['delay20']);
    expect(store.draft).not.toHaveProperty('message_signatures');
    expect(start).not.toHaveBeenCalled();
  });
});
