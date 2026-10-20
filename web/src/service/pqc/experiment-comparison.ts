import type { ExperimentResultEntry } from './generated/contracts';
import { signatureKey } from './experiment-store';

function stable(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stable).join(',')}]`;
  if (value && typeof value === 'object')
    return JSON.stringify(
      Object.entries(value)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([key, item]) => [key, stable(item)])
    );
  return JSON.stringify(value);
}

export function comparisonLabel(first: ExperimentResultEntry, second: ExperimentResultEntry): string {
  if (first.dataset.dataset_digest !== second.dataset.dataset_digest) return '不同批次内容，分别展示';
  if (first.scenario !== second.scenario) return '场景变化，分别分析';
  const completed = new Set(['COMPLETED', 'COMPLETED_WITH_REJECTIONS']);
  if (!first.result || !second.result || !completed.has(first.result.state) || !completed.has(second.result.state))
    return '结果未完成，不计算性能结论';
  if (first.observations_reason_code === 'PROFILE_MISMATCH' || second.observations_reason_code === 'PROFILE_MISMATCH')
    return '实际 TLS 握手与绑定不一致，不进行性能对照';
  const left = first.result;
  const right = second.result;
  const controls = [
    'generator_version',
    'packet_size',
    'threads',
    'concurrency',
    'connection_policy',
    'connect_timeout_s',
    'packet_timeout_s',
    'run_timeout_s',
    'timing_policy'
  ] as const;
  if (
    left.environment_digest !== right.environment_digest ||
    controls.some(key => left.config[key] !== right.config[key])
  )
    return '环境或控制条件不同';
  const signatureChanged = signatureKey(first.signature.selection) !== signatureKey(second.signature.selection);
  const keyChanged = first.key_establishment.key_establishment_id !== second.key_establishment.key_establishment_id;
  if (
    !signatureChanged &&
    (first.signature.capability.binary_sha256 !== second.signature.capability.binary_sha256 ||
      first.signature.capability.actual_implementation !== second.signature.capability.actual_implementation)
  )
    return '同一签名的构建或实际实现发生变化';
  const tlsPolicy = (value: typeof left.config.tls_profile) =>
    Object.fromEntries(
      Object.entries(value).filter(([key]) => !['id', 'expected_group', 'endpoint_ref'].includes(key))
    );
  if (stable(tlsPolicy(left.config.tls_profile)) !== stable(tlsPolicy(right.config.tls_profile)))
    return 'TLS 证书、策略或构建证据不同，查看完整配置';
  if (signatureChanged && keyChanged) return '组合变化，不归因于单一算法';
  if (signatureChanged) return '签名配置对照';
  if (keyChanged) return 'TLS 密钥建立配置对照';
  if (stable(left.build_ids) !== stable(right.build_ids)) return '同配置构建证据发生变化';
  return '相同配置的独立实验';
}
