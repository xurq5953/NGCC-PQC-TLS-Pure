import type { Case } from './benchmark-api';

export const KEM_CPU = [
  { key: 'kem_keygen_cpu_ns', label: 'KeyGen · 客户端', role: 'client', color: '#3778dc' },
  { key: 'kem_encaps_cpu_ns', label: 'Encaps · 服务端', role: 'server', color: '#1cb7bd' },
  { key: 'kem_decaps_cpu_ns', label: 'Decaps · 客户端', role: 'client', color: '#8363d5' }
];
export const SIGN_CPU = [
  { key: 'tls_certverify_sign_cpu_ns', label: 'Sign · 服务端', role: 'server', color: '#6c66d4' },
  { key: 'tls_certverify_verify_cpu_ns', label: 'Verify · 客户端', role: 'client', color: '#ec8a37' }
];
export const HYBRID_CPU = [
  { key: 'hybrid_keygen_cpu_ns', label: 'Hybrid KeyGen · 客户端', role: 'client', color: '#3778dc' },
  { key: 'hybrid_encaps_cpu_ns', label: 'Hybrid Encaps · 服务端', role: 'server', color: '#1cb7bd' },
  { key: 'hybrid_decaps_cpu_ns', label: 'Hybrid Decaps · 客户端', role: 'client', color: '#8363d5' }
];
export const NETWORK_STAGES = [
  { key: 'tcp_connect_observed_ms', label: 'TCP 建连', role: 'client', color: '#5599d7' },
  { key: 'tls_phase_observed_ms', label: 'TLS 阶段', role: 'client', color: '#8074da' },
  { key: 'post_tls_exchange_ms', label: 'TLS 后请求与确认', role: 'client', color: '#21af9b' }
];
export interface StageMetric {
  key: string;
  label: string;
  role: string;
  color: string;
}
export function stageValue(row: Case, key: string, percentile: 'p50' | 'p95'): number | null {
  const cpu = key.endsWith('_cpu_ns');
  if (
    cpu &&
    (row.summary.tls_crypto_cpu?.source !== 'instrumented_tls_handshake' ||
      row.summary.tls_crypto_cpu?.clock !== 'CLOCK_THREAD_CPUTIME_ID' ||
      row.summary.tls_crypto_cpu?.trace_status !== 'verified')
  )
    return null;
  const stats = row.summary.metrics[key];
  const value = stats?.[percentile];
  if (!stats?.count) return null;
  if (typeof value === 'string' && /^\d+$/.test(value) && BigInt(value) <= BigInt(Number.MAX_SAFE_INTEGER))
    return Number(value);
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && (!cpu || Number.isSafeInteger(value))
    ? value
    : null;
}
export const stageNetworkKey = (row: Case): string =>
  JSON.stringify([row.network_profile_id, row.network_profile, row.topology]);
const NETWORK_LABELS: Record<string, string> = {
  local: '本地网络',
  delay20: '附加延迟（20 ms/方向）',
  limited: '受限网络'
};
export const stageNetworkLabel = (row: Case): string =>
  NETWORK_LABELS[row.network_profile_id] ?? row.network_profile_id;
export function stageLabel(row: Case, includeNetwork = false): string {
  const algorithms = `${row.signature_label ?? row.tls_authentication_id} / ${row.kem_label ?? row.key_establishment_id}`;
  return includeNetwork ? `${algorithms} · ${stageNetworkLabel(row)}` : algorithms;
}
