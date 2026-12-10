import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { ref } from 'vue';
import { flushPromises, mount } from '@vue/test-utils';
import * as api from '@/service/pqc/benchmark-api';
import type { Case, Group } from '@/service/pqc/benchmark-api';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import { KEM_CPU, stageValue } from '@/service/pqc/stage-analysis';
import BenchmarkResults from '../BenchmarkResults.vue';
import ExperimentProgress from '../ExperimentProgress.vue';
import StageAnalysis from '../StageAnalysis.vue';
import StageColumnChart from '../StageColumnChart.vue';
import TlsResultCharts from '../TlsResultCharts.vue';

const charts = vi.hoisted(() => ({ factories: [] as (() => any)[] }));
vi.mock('@/hooks/common/echarts', () => ({
  useEcharts: (factory: () => any) => {
    charts.factories.push(factory);
    return { domRef: ref(), updateOptions: vi.fn() };
  }
}));
vi.mock('@/service/pqc/benchmark-api', () => ({ group: vi.fn(), samples: vi.fn() }));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));
const stats = (p50: number | string, p95: number | string = p50) => ({
  count: 2,
  p50,
  p95,
  unit: 'ms',
  scope: 'success',
  small_sample: true,
  reason: null
});
function row(id: string, network = 'local'): Case {
  return {
    case_id: id,
    signature_label: `Signature ${id}`,
    tls_authentication_id: 'sig',
    key_establishment_id: 'kem',
    network_profile_id: network,
    topology: 'netns',
    tls_profile: {},
    relative_elapsed: null,
    relative_elapsed_reason: null,
    summary: {
      success_rate_denominator: 2,
      throughput_reason: null,
      planned_repeats: 2,
      started_repeats: 2,
      success: 2,
      failed: 0,
      timeout: 0,
      cancelled: 0,
      not_run: 0,
      confirmed_count: 200,
      success_rate: 1,
      confirmed_throughput: 100,
      metrics: {
        tls_phase_observed_ms: stats(2, 9),
        tcp_connect_observed_ms: stats(1),
        kem_keygen_cpu_ns: stats('9000', '12000')
      },
      tls_crypto_cpu: {
        source: 'instrumented_tls_handshake',
        clock: 'CLOCK_THREAD_CPUTIME_ID',
        scope: 'evp_operation_boundary',
        trace_status: 'verified',
        missing_reasons: {}
      }
    }
  } as Case;
}
const slot = { template: '<div><slot /></div>' };
const global = {
  stubs: {
    NSelect: true,
    NRadioGroup: { ...slot, name: 'NRadioGroup' },
    NRadioButton: slot,
    NButton: { name: 'NButton', template: '<button><slot /></button>' },
    NEmpty: true,
    NAlert: slot,
    NTable: { template: '<table><slot /></table>' }
  }
};
describe('result page scoped changes', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
    charts.factories = [];
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('separates throughput from comparison charts and labels each sampling denominator', async () => {
    const store = usePqcExperimentStore();
    const item = row('case');
    item.summary.confirmation_rate = 0.75;
    item.summary.attempt_success_rate = 0.8;
    item.summary.cycle_success_rate = 0.5;
    const group = (sampling_policy: api.Draft['sampling_policy']) =>
      ({
        group_id: sampling_policy,
        status: 'completed',
        config: { method: 'tls-benchmark-v1', draft: { sampling_policy } },
        cases: [item],
        summary: item.summary
      }) as Group;
    store.group = group('successful_repeats');
    const wrapper = mount(BenchmarkResults, {
      global: {
        stubs: {
          ...global.stubs,
          NTabs: { props: ['value'], template: '<div :data-active-tab="value"><slot /></div>' },
          NTabPane: { props: ['name'], template: '<section :data-result-tab="name"><slot /></section>' },
          NCollapse: slot,
          NCollapseItem: slot,
          NPagination: true,
          NSwitch: true,
          TlsResultCharts: true,
          StageAnalysis: true,
          SampleDetails: true
        }
      }
    });
    const performance = () => wrapper.get('[data-result-tab="performance"]');
    const results = () => performance().get('[data-testid="fixed-cycle-results"]').text();
    const comparison = wrapper.get('[data-result-tab="overall"]');
    expect(comparison.findComponent(TlsResultCharts).exists()).toBe(true);
    expect(comparison.find('[data-testid="fixed-cycle-results"]').exists()).toBe(false);
    expect(performance().findComponent(TlsResultCharts).exists()).toBe(false);
    expect(wrapper.get('[data-active-tab]').attributes('data-active-tab')).toBe('overall');
    expect(results()).toContain('尝试成功率');
    expect(results()).toContain('80.0%');
    expect(wrapper.findComponent(StageAnalysis).exists()).toBe(true);
    store.group = group('planned_cycles');
    await flushPromises();
    expect(results()).toContain('周期成功率');
    expect(results()).toContain('50.0%');
    expect(results()).toContain('75.0%');
    expect(wrapper.find('[data-result-tab="overall"]').exists()).toBe(false);
    expect(wrapper.get('[data-active-tab]').attributes('data-active-tab')).toBe('performance');
    expect(wrapper.findComponent(StageAnalysis).exists()).toBe(false);
    wrapper.unmount();
  });

  it.each([0, 1, 25, 50, 99, 100, -1, 101, Number.NaN, Number.POSITIVE_INFINITY])(
    'uses one normalized percentage for number and fill: %s',
    async input => {
      const wrapper = mount(ExperimentProgress, {
        props: {
          status: 'running',
          progress: { phase: 'transport', percent: input, completed_repeats: 0, total_repeats: 100 }
        }
      });
      const expected = Number.isFinite(input) ? Math.min(100, Math.max(0, input)) : 0;
      expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe(String(expected));
      expect(wrapper.get('.progress-fill').attributes('style')).toContain(`width: ${expected}%`);
      expect(wrapper.get('strong').text()).toBe(`${expected}%`);
      await wrapper.setProps({ status: 'cancelled' });
      expect(wrapper.get('.progress-fill').classes()).not.toContain('active');
      wrapper.unmount();
    }
  );

  it('polls live progress even while samples hang, ignores stale groups, and resumes after leaving', async () => {
    vi.useFakeTimers();
    const store = usePqcExperimentStore();
    vi.mocked(api.samples).mockImplementation(() => new Promise(() => {}));
    vi.mocked(api.group)
      .mockResolvedValueOnce({ group_id: 'a', status: 'running', progress: { percent: 25 } } as Group)
      .mockResolvedValueOnce({ group_id: 'a', status: 'running', progress: { percent: 50 } } as Group)
      .mockResolvedValue({ group_id: 'b', status: 'completed', progress: { percent: 100 } } as Group);
    await store.openGroup('a');
    expect(store.group?.progress?.percent).toBe(25);
    await vi.advanceTimersByTimeAsync(1000);
    expect(store.group?.progress?.percent).toBe(50);
    expect(api.samples).toHaveBeenCalledTimes(1);
    store.release();
    await vi.advanceTimersByTimeAsync(1000);
    expect(api.group).toHaveBeenCalledTimes(2);
    store.activateReadOnly();
    await store.openGroup('b');
    expect(store.group?.progress?.percent).toBe(100);
    expect(store.samplePage).toBeNull();
    await vi.advanceTimersByTimeAsync(1000);
    expect(api.group).toHaveBeenCalledTimes(3);
    store.release();
  });

  it.each([8, 30, 100])(
    'defaults to four same-network cases, limits charts to six, and retains the full table (%s cases)',
    async count => {
      const rows = Array.from({ length: count }, (_, i) => row(String(i), i < 10 ? 'local' : 'delay20'));
      const wrapper = mount(StageAnalysis, {
        props: { rows, tls: true },
        global: { ...global, stubs: { ...global.stubs, StageColumnChart: true } }
      });
      expect(wrapper.findAllComponents(StageColumnChart)).toHaveLength(3);
      expect(wrapper.findComponent(StageColumnChart).props('rows')).toHaveLength(4);
      expect(wrapper.findAll('tbody tr')).toHaveLength(Math.min(count, 10));
      wrapper.findAllComponents({ name: 'NSelect' })[1].vm.$emit(
        'update:value',
        rows.slice(0, 8).map(item => item.case_id)
      );
      await flushPromises();
      expect(wrapper.findComponent(StageColumnChart).props('rows')).toHaveLength(6);
      expect(wrapper.text()).toContain('最多比较 6');
      wrapper.findComponent({ name: 'NRadioGroup' }).vm.$emit('update:value', 'p95');
      await flushPromises();
      expect(wrapper.findComponent(StageColumnChart).props('percentile')).toBe('p95');
      expect(api.group).not.toHaveBeenCalled();
      await wrapper.setProps({ rows: [row('other', 'delay20')] });
      expect(wrapper.findComponent(StageColumnChart).props('rows')[0].case_id).toBe('other');
      wrapper.unmount();
    }
  );

  it('uses independent zero-based axes and missing values without stacks or wall-to-CPU conversion', () => {
    const old = row('old');
    delete old.summary.tls_crypto_cpu;
    expect(stageValue(old, 'kem_keygen_cpu_ns', 'p50')).toBeNull();
    const wrapper = mount(StageColumnChart, {
      props: { rows: [row('one'), old], metrics: KEM_CPU, percentile: 'p50', cpu: true, title: 'KEM', subtitle: '' }
    });
    const options = charts.factories.at(-1)!();
    expect(options.xAxis.type).toBe('category');
    expect(options.yAxis).toMatchObject({ type: 'value', min: 0, name: 'µs' });
    expect(options.series[0].data).toEqual([9, '-']);
    expect(options.series.every((series: any) => series.type === 'bar' && !series.stack)).toBe(true);
    wrapper.unmount();
  });

  it('displays measured hybrid CPU as combined work while keeping pure KEM fields missing', () => {
    const item = row('hybrid');
    item.summary.tls_crypto_cpu!.kem_scope = 'hybrid_combined';
    item.summary.metrics.hybrid_keygen_cpu_ns = stats('18000');
    item.summary.metrics.hybrid_encaps_cpu_ns = stats('27000');
    item.summary.metrics.hybrid_decaps_cpu_ns = stats('35000');
    delete item.summary.metrics.kem_keygen_cpu_ns;
    const wrapper = mount(StageAnalysis, {
      props: { rows: [item], tls: true },
      global: { ...global, stubs: { ...global.stubs, StageColumnChart: true } }
    });
    const chart = wrapper.findComponent(StageColumnChart);
    expect(chart.props('title')).toBe('混合密钥建立 CPU');
    expect(chart.props('subtitle')).toContain('PQC + 经典');
    expect(chart.props('metrics')[0].key).toBe('hybrid_keygen_cpu_ns');
    expect(wrapper.get('tbody').text()).toContain('18');
    expect(wrapper.get('thead').text()).toContain('Hybrid KeyGen');
    wrapper.unmount();
  });

  it('overlays CDF cases with independent pagination, filters bad samples, and retries one case', async () => {
    const rows = [row('a'), row('b'), row('c')];
    vi.mocked(api.samples).mockImplementation(async (_group, page = 1, _scope, id) => {
      if (id === 'c') throw new Error('sample failure');
      return {
        items: [
          { case_id: id, status: 'success', curl: { tls_phase_observed_ms: page } },
          { case_id: id, status: 'failed', curl: { tls_phase_observed_ms: 900 } }
        ],
        page,
        page_size: 2,
        total: 4
      };
    });
    const wrapper = mount(TlsResultCharts, { props: { groupId: 'g', rows }, global });
    await flushPromises();
    await wrapper.get('[data-case-id="b"]').trigger('click');
    await wrapper.get('[data-case-id="c"]').trigger('click');
    await flushPromises();
    const options = charts.factories.at(-1)!();
    expect(options.series).toHaveLength(3);
    expect(options.series[0].data).toContainEqual([2, 1]);
    expect(options.series[0].name).toContain('n=2');
    expect(options.series[0].data.some((point: number[]) => point[0] === 900)).toBe(false);
    expect(wrapper.get('[data-cdf-case="c"]').text()).toContain('读取失败');
    const aCalls = vi.mocked(api.samples).mock.calls.filter(call => call[3] === 'a').length;
    await wrapper.get('[data-cdf-case="c"] button').trigger('click');
    await flushPromises();
    expect(vi.mocked(api.samples).mock.calls.filter(call => call[3] === 'a')).toHaveLength(aCalls);
    await wrapper.setProps({ groupId: 'new', rows: [row('new')] });
    await flushPromises();
    expect(wrapper.find('[data-cdf-case="a"]').exists()).toBe(false);
    expect(charts.factories.at(-1)!().series).toHaveLength(1);
    wrapper.unmount();
  });

  it('bounds CDF concurrency and selection, and aborts stale sample requests', async () => {
    const scopes: AbortSignal[] = [];
    vi.mocked(api.samples).mockImplementation((_id, _page, scope) => {
      scopes.push(scope!.signal!);
      return new Promise(() => {});
    });
    const rows = Array.from({ length: 10 }, (_, i) => row(String(i)));
    const wrapper = mount(TlsResultCharts, { props: { groupId: 'g', rows }, global });
    await flushPromises();
    wrapper.findComponent({ name: 'NSelect' }).vm.$emit(
      'update:value',
      rows.map(item => item.case_id)
    );
    await flushPromises();
    expect(scopes.filter(scope => !scope.aborted)).toHaveLength(3);
    expect(wrapper.findAll('[data-cdf-case]')).toHaveLength(8);
    expect(wrapper.text()).toContain('最多比较 8');
    await wrapper.setProps({ rows: [rows[9]] });
    await flushPromises();
    expect(scopes.slice(0, -1).every(scope => scope.aborted)).toBe(true);
    wrapper.unmount();
    expect(scopes.every(scope => scope.aborted)).toBe(true);
  });
});
