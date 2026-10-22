import type { Case } from './benchmark-api';

export const BENCHMARK_METRICS = [
  {
    key: 'online_elapsed_ms',
    label: '在线链路耗时',
    unit: 'ms',
    hint: '成功轮次的在线链路耗时，越低越快；不包含 Case 准备。'
  },
  {
    key: 'confirmed_throughput',
    label: '确认吞吐',
    unit: '条/s',
    hint: '服务端计算的确认吞吐，越高越好；不计算分位数。'
  },
  { key: 'sign_compute_ns', label: '消息签名计算', unit: 'ns', hint: '原生适配器测得的签名计算时间，跨进程单列。' },
  {
    key: 'verify_compute_ns',
    label: '接收端验签计算',
    unit: 'ns',
    hint: '原生适配器测得的验签计算时间，不与链路计时相加。'
  },
  {
    key: 'tls_phase_observed_ms',
    label: 'TLS 阶段观测',
    unit: 'ms',
    hint: '包含协议与传输开销，不等同于纯握手或 KEM 计算时间。'
  }
] as const;
export type BenchmarkMetric = (typeof BENCHMARK_METRICS)[number]['key'];

export function benchmarkValue(item: Case, metric: BenchmarkMetric, percentile: 'p50' | 'p95'): number | null {
  const stats = item.summary.metrics[metric];
  const value =
    metric === 'confirmed_throughput'
      ? item.summary.confirmed_throughput
      : stats && stats.count > 0
        ? stats[percentile]
        : null;
  // Preserve exact large-integer strings in detail/export; never round them for plotting.
  if (typeof value === 'string' && /^\d+$/.test(value) && BigInt(value) <= BigInt(Number.MAX_SAFE_INTEGER))
    return Number(value);
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

export function benchmarkMatrix(cases: Case[]) {
  const signature = (item: Case) =>
    JSON.stringify([item.signature.algorithm_id, item.signature.parameter_set_id, item.signature.implementation_id]);
  const condition = (item: Case) =>
    JSON.stringify([item.key_establishment_id, item.tls_authentication_id, item.network_profile_id, item.topology]);
  const columns = [
    ...new Map(
      cases.map(item => [
        condition(item),
        {
          key: condition(item),
          label: item.key_establishment_id,
          authentication: item.tls_authentication_id,
          network: item.network_profile_id,
          topology: item.topology
        }
      ])
    ).values()
  ];
  const rows = [
    ...new Map(
      cases.map(item => [
        signature(item),
        {
          key: signature(item),
          ...item.signature,
          cells: columns.map(column =>
            cases.filter(other => signature(other) === signature(item) && condition(other) === column.key)
          )
        }
      ])
    ).values()
  ];
  return { columns, rows };
}
