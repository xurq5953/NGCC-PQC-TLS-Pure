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
  {
    key: 'tls_phase_observed_ms',
    label: 'TLS 阶段观测',
    unit: 'ms',
    hint: '包含协议与传输开销，不等同于纯握手或 KEM 计算时间。'
  }
] as const;
export type BenchmarkMetric = (typeof BENCHMARK_METRICS)[number]['key'] | 'sign_compute_ns' | 'verify_compute_ns';

export function caseSignatureLabel(item: Case): string {
  return item.signature
    ? `${item.signature.algorithm_id} ${item.signature.parameter_set_id}`
    : (item.signature_label ?? item.tls_authentication_id);
}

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
  const signature = (item: Case) => JSON.stringify(item.signature ?? item.tls_authentication_id);
  const condition = (item: Case) =>
    JSON.stringify([
      item.key_establishment_id,
      item.signature ? item.tls_authentication_id : null,
      item.network_profile_id,
      item.topology
    ]);
  const columns = [
    ...new Map(
      cases.map(item => [
        condition(item),
        {
          key: condition(item),
          label: item.kem_label ?? item.key_establishment_id,
          authentication: item.signature ? item.tls_authentication_id : '',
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
          label: caseSignatureLabel(item),
          cells: columns.map(column =>
            cases.filter(other => signature(other) === signature(item) && condition(other) === column.key)
          )
        }
      ])
    ).values()
  ];
  return { columns, rows };
}
