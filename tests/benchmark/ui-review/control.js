// Synthetic transport only. No credentials, live data, or external service calls.
export class PqcControlError extends Error {}
const groupId = '11111111-1111-4111-8111-111111111111';
const datasetId = '22222222-2222-4222-8222-222222222222';
const signatures = ['ML-DSA-44', 'ML-DSA-65', 'Aigis-Sig-I', 'TRINE-I'].flatMap((parameter, index) => ['ref', 'avx2'].map(implementation => ({
  selection: { algorithm_id: index < 2 ? 'ML-DSA' : index === 2 ? 'AIGIS-SIG+' : 'TRINE', parameter_set_id: parameter, implementation_id: implementation },
  capability: { available: !(index === 3 && implementation === 'avx2'), reason_code: 'IMPLEMENTATION_UNAVAILABLE', requested_implementation: implementation, actual_implementation: implementation, build_id: 'synthetic-build' },
  security_classification: { classification_id: index === 1 ? 'cat3' : 'cat2', label: index === 1 ? 'NIST Category 3' : 'NIST Category 2', source_ref: 'Synthetic fixture' }
})));
const options = {
  spec_version: 'bench-3',
  validation: 'on_start',
  tls_backends: [{ id: 'oqs-reference', label: 'OpenSSL + OQS', available: true }],
  signatures: [...[44, 65, 87].map((parameter, index) => ({
    id: `auth-nist-mldsa${parameter}`, label: `ML-DSA-${parameter}`, family: 'ML-DSA', parameter_set: String(parameter), collection: 'NIST', available: true, security_level: [2, 3, 5][index], modes: ['pure_pqc', 'hybrid']
  })),
    { id: 'auth-ngcc-aigis-sig-plus-i-sha3', label: 'Aigis-Sig+ I-sha3', family: 'Aigis-Sig+', parameter_set: 'I-sha3', collection: 'NGCC', available: true, security_level: 1, claimed_security_bits: 128, security_level_basis: '声明强度保守映射，非 NIST 认证', hash_backend: 'SHA3', modes: ['pure_pqc', 'hybrid'] },
    { id: 'auth-ngcc-tins-reference-iccs', label: 'TINS Reference / ICCS', family: 'TINS', collection: 'NGCC', available: true, runtime_issue: '合成诊断：上次证书准备未完成', security_level: null, uses_iccs: true, modes: ['pure_pqc', 'hybrid'] },
    { id: 'auth-classic-ecdsa-p256', label: 'ECDSA P-256', family: 'ECDSA', collection: '经典', available: true, security_level: null, modes: ['hybrid'] },
    { id: 'auth-classic-sm2', label: 'SM2', family: 'SM2', collection: '经典', available: false, reason: '当前后端未实现 SM2 TLS 1.3 身份认证', modes: ['hybrid'] }
  ],
  key_establishments: [512, 768].map((parameter, index) => ({
    id: `ke-nist-mlkem${parameter}`, label: `ML-KEM-${parameter}`, family: 'ML-KEM', parameter_set: String(parameter), collection: 'NIST', available: true, security_level: [1, 3][index], modes: parameter === 512 ? ['pure_pqc'] : ['pure_pqc', 'hybrid'], classical_groups: parameter === 512 ? [] : ['x25519', 'p256']
  })),
  network_profiles: [
    { id: 'local', label: '本地基线', topology: 'netns', available: true, delay_ms_per_direction: 0, rate_mbit_per_direction: null, loss_percent_per_direction: 0 },
    { id: 'delay20', label: '附加延迟 20 ms', topology: 'netns', available: true, delay_ms_per_direction: 20, rate_mbit_per_direction: null, loss_percent_per_direction: 0 },
    { id: 'limited', label: '受限网络', topology: 'netns', available: true, delay_ms_per_direction: 50, rate_mbit_per_direction: 10, loss_percent_per_direction: 1 }
  ],
  limits: { cases: 200, repeats: 1000, repetitions: 100 }
};
const dataset = { dataset_id: datasetId, display_name: '算法对比 · 固定模拟付款批次', item_count: 100, raw_bytes: 25600, generator_version: 'synthetic', seed: 1, dataset_digest: 'synthetic-digest', created_at: '2026-10-22 01:00', deleted_at: null };
const stats = (value, unit = 'ms') => ({ count: 5, p50: value, p95: typeof value === 'number' ? value * 1.2 : value, unit, scope: 'success', small_sample: true, reason: null });
const summary = value => ({ metrics: { online_elapsed_ms: stats(value), tls_phase_observed_ms: stats(value / 2), tcp_connect_observed_ms: stats(1), post_tls_exchange_ms: stats(value / 3), sign_compute_ns: stats('123456', 'ns'), verify_compute_ns: stats('9007199254740993', 'ns') }, success_rate_denominator: 5, throughput_reason: null, planned_repeats: 5, started_repeats: 5, success: 5, failed: 0, timeout: 0, cancelled: 0, not_run: 0, confirmed_count: 500, success_rate: 1, confirmed_throughput: 5000 / value });
const cases = signatures.filter(item => item.capability.available).flatMap((item, index) => options.key_establishments.map((key, keyIndex) => ({
  case_id: `case-${index}-${keyIndex}`, signature: item.selection, key_establishment_id: key.id, tls_authentication_id: 'auth-ecdsa-p256', network_profile_id: 'local', topology: 'netns', tls_profile: { certificate: { public_key_type: 'ECDSA', ca_public_key_type: 'ECDSA', issuer_signature_algorithm: 'ECDSA-SHA256', leaf_der_bytes: 512, sent_chain_der_bytes: 1024 }, probe: {} }, relative_elapsed: null, relative_elapsed_reason: null, summary: summary(45 + index * 13 + keyIndex * 18)
})));
const draft = { spec_version: 'bench-1', dataset: { source: 'existing', dataset_id: datasetId }, message_signatures: [signatures[0].selection], key_establishment_ids: ['ke-x25519-mlkem768'], tls_authentication_ids: ['auth-ecdsa-p256'], network_profile_ids: ['local'], repetitions: 5 };
const group = { group_id: groupId, status: 'completed', current: null, error: null, cases, config: { draft, dataset, method: 'fullchain-curl-v1' }, summary: { ...summary(80), planned_repeats: cases.length * 5, started_repeats: cases.length * 5, success: cases.length * 5, confirmed_count: cases.length * 500 } };
const allSamples = cases.flatMap(item => Array.from({ length: 5 }, (_, index) => ({ case_id: item.case_id, repeat_index: index + 1, request_id: `request-${item.case_id}-${index}`, status: 'success', confirmed_count: 100, online_elapsed_ms: 42 + index, curl: { tcp_connect_observed_ms: 1, tls_phase_observed_ms: 21 }, sign_compute_ns: '123456', verify_compute_ns: '9007199254740993' })));
const tlsGroupId = '33333333-3333-4333-8333-333333333333';
const tlsCases = ['Ed25519', 'ML-DSA-44', 'ML-DSA-65', 'ML-DSA-87'].flatMap((signature, index) =>
  [[0, 0], [20, 0], [50, 1]].map(([delay, loss], network) => ({
    ...cases[0],
    case_id: `tls-${index}-${network}`,
    signature: undefined,
    signature_label: signature,
    kem_label: 'X25519MLKEM768',
    tls_authentication_id: signature,
    network_profile_id: ['local', 'delay20', 'limited'][network],
    network_profile: { delay_ms_per_direction: delay, loss_percent_per_direction: loss },
    summary: summary(2 * (delay + index * 4 + 5))
  }))
);
const tlsGroup = {
  ...group,
  group_id: tlsGroupId,
  cases: tlsCases,
  summary: { ...summary(80), planned_repeats: tlsCases.length * 5, started_repeats: tlsCases.length * 5, success: tlsCases.length * 5, confirmed_count: tlsCases.length * 500 },
  config: { ...group.config, method: 'tls-curl-v1' }
};
// Representative successful repeats, including one pre-instrumentation case.
for (const [index, item] of tlsCases.entries()) {
  const point = (repeat, factor) => {
    const total = item.summary.metrics.online_elapsed_ms.p50 * factor;
    const operations = { keygen: 0.15, sign: total * 0.12, verify: total * 0.08, encaps: 0.3, decaps: 0.2 };
    return { repeat_index: repeat, total_ms: total, operations_ms: index === 1 ? {} : operations,
      other_ms: index === 1 ? null : total - Object.values(operations).reduce((a, b) => a + b, 0),
      transport_ms: { tcp_connect_observed_ms: total * 0.1, tls_phase_observed_ms: total * 0.5, post_tls_exchange_ms: total * 0.4 } };
  };
  item.summary.stage_breakdown = { p50: point(3, 1), p95: point(5, 2) };
  // Test-only observations, never written to the experiment API or filesystem.
  if (index !== 3) {
    item.summary.tls_crypto_cpu = { source: 'instrumented_tls_handshake', clock: 'CLOCK_THREAD_CPUTIME_ID', scope: 'evp_operation_boundary', trace_status: 'verified', missing_reasons: {} };
    for (const [i, key] of ['kem_keygen_cpu_ns', 'kem_encaps_cpu_ns', 'kem_decaps_cpu_ns', 'tls_certverify_sign_cpu_ns', 'tls_certverify_verify_cpu_ns'].entries()) item.summary.metrics[key] = stats(String((i + 1) * 11000 + index * 1000), 'ns');
  }
}
const tlsSamples = tlsCases.flatMap(item => [
  ...[0.8, 0.9, 1, 1.2, 2].map((factor, index) => ({
    case_id: item.case_id,
    repeat_index: index + 1,
    status: 'success',
    curl: { tls_phase_observed_ms: item.summary.metrics.tls_phase_observed_ms.p50 * factor }
  })),
  { case_id: item.case_id, status: 'failed', curl: { tls_phase_observed_ms: 900 } }
]);
function page(items, number = 1) { return { items: items.slice((number - 1) * 20, number * 20), page: number, page_size: 20, total: items.length }; }
export async function control(config) {
  window.__reviewCalls ??= [];
  window.__reviewCalls.push({ url: config.url, method: config.method ?? 'get', params: config.params, data: config.data });
  const route = config.url.replace('/api/pqc/v1/bench', '');
  if (route === '/options') {
    if (window.__reviewOptionsFailure) throw new Error('合成目录读取失败');
    return structuredClone(options);
  }
  if (route === '/datasets') return config.method === 'post' ? structuredClone(dataset) : page([dataset]);
  if (route.startsWith('/datasets/')) return { ...page([]), metadata: structuredClone(dataset) };
  if (route === '/preview') { const d = config.data; const count = d.message_signatures.length * d.key_establishment_ids.length * d.tls_authentication_ids.length * d.network_profile_ids.length; return { can_execute: true, case_count: count, planned_repeats: count * d.repetitions, planned_messages: count * d.repetitions * 100 }; }
  if (route === '/experiments') return config.method === 'post' ? { group_id: groupId, status: 'completed' } : page([{ group_id: groupId, status: 'completed', created_at: '2026-10-22 01:00', case_count: cases.length, planned_repeats: cases.length * 5 }]);
  if (route === `/experiments/${tlsGroupId}`) return structuredClone({ ...tlsGroup, status: window.__reviewProgress != null && window.__reviewProgress < 100 ? 'running' : 'completed', progress: { phase: 'transport', percent: window.__reviewProgress ?? 100, completed_repeats: Math.floor((window.__reviewProgress ?? 100) / 100 * tlsGroup.summary.planned_repeats), total_repeats: tlsGroup.summary.planned_repeats } });
  if (route === `/experiments/${tlsGroupId}/samples`) {
    return page(tlsSamples.filter(item => !config.params?.case_id || item.case_id === config.params.case_id), config.params?.page);
  }
  if (route.endsWith('/samples')) return page(allSamples.filter(item => !config.params?.case_id || item.case_id === config.params.case_id), config.params?.page);
  if (route === `/experiments/${groupId}`) {
    if (config.params?.representation) return { filename: `synthetic.${config.params.representation}`, content_type: 'text/plain', content: config.params.representation === 'json' ? JSON.stringify(group) : 'case_id,online_elapsed_ms\ncase-0-0,45' };
    return structuredClone(group);
  }
  throw new Error(`Unexpected fixture request ${route}`);
}
