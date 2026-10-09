/** Prep-only projection of a same-Run, exact-byte public observation artifact. */
import type { Attempt, GatewayContext, Implementation, ReasonCode } from '@/service/pqc/generated/contracts';
import errors from '@/service/pqc/generated/errors.json';
import definitions from '@/service/pqc/generated/defs.json';
import type {
  ArtifactContent,
  ArtifactManifestEntry,
  CertificatePublicFactsView,
  ObservationEvidenceRef,
  ObservedRunDetails
} from './types';

type RecordValue = Record<string, unknown>;
const MAX_BYTES = 16 * 1024 * 1024;
const SHA256 = new RegExp(definitions.$defs.sha256.pattern);
const UUID = new RegExp(definitions.$defs.uuid.pattern);
const ENTITY = new RegExp(definitions.$defs.entity_id.pattern);
const ALGORITHM_ID = new RegExp(definitions.$defs.algorithm_id.pattern);
const CONTROLLED_REF = new RegExp(definitions.$defs.controlled_ref.pattern);

function controlledRef(value: unknown): value is string {
  return typeof value === 'string' && CONTROLLED_REF.test(value) && !value.includes('..');
}

function record(value: unknown): RecordValue | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? (value as RecordValue) : null;
}

function reason(value: unknown): ReasonCode | null {
  if (value === null) return null;
  if (typeof value === 'string' && Object.hasOwn(errors, value)) return value as ReasonCode;
  throw new Error('观察产物包含未知原因码');
}

function implementation(value: unknown): Implementation | null {
  if (value === null) return null;
  if (value === 'ref' || value === 'avx2' || value === 'auto' || value === 'unknown') return value;
  throw new Error('观察产物包含未知实现');
}

function gatewayContext(value: unknown, requestId: string): GatewayContext | null {
  if (value === null) return null;
  const gateway = record(value);
  if (
    !gateway ||
    gateway.request_id !== requestId ||
    typeof gateway.nginx_request_id !== 'string' ||
    !/^[0-9a-f]{32}$/.test(gateway.nginx_request_id) ||
    typeof gateway.actual_group !== 'string' ||
    !definitions.$defs.actual_group.enum.includes(gateway.actual_group) ||
    gateway.cipher !== 'TLS_AES_128_GCM_SHA256' ||
    gateway.tls_version !== 'TLSv1.3' ||
    gateway.connection_requests !== 1 ||
    gateway.early_data !== false ||
    gateway.session_reused !== false ||
    typeof gateway.connection_id !== 'string' ||
    !ENTITY.test(gateway.connection_id) ||
    !controlledRef(gateway.gateway_auth_ref) ||
    typeof gateway.tls_profile_id !== 'string' ||
    !ALGORITHM_ID.test(gateway.tls_profile_id)
  ) {
    throw new Error('网关观察字段与当前请求或协议不一致');
  }
  return gateway as GatewayContext;
}

function certificateFacts(value: unknown): CertificatePublicFactsView | null {
  if (value == null) return null;
  const certificate = record(value);
  if (!certificate) throw new Error('证书观察字段不合法');
  const stringKeys = ['server_name', 'public_key_type', 'issuer_signature_algorithm'];
  const nullableKeys = ['handshake_certificate_verify_algorithm', 'handshake_certificate_verify_reason'];
  const digestKeys = ['server_certificate_der_sha256', 'ca_certificate_der_sha256'];
  if (
    stringKeys.some(key => key in certificate && typeof certificate[key] !== 'string') ||
    nullableKeys.some(key => key in certificate && certificate[key] !== null && typeof certificate[key] !== 'string') ||
    digestKeys.some(
      key => key in certificate && (typeof certificate[key] !== 'string' || !SHA256.test(certificate[key] as string))
    ) ||
    ('same_chain_for_both_profiles' in certificate && typeof certificate.same_chain_for_both_profiles !== 'boolean')
  ) {
    throw new Error('证书观察字段不合法');
  }
  const keys = [...stringKeys, ...nullableKeys, ...digestKeys, 'same_chain_for_both_profiles'];
  return Object.fromEntries(
    keys.filter(key => key in certificate).map(key => [key, certificate[key]])
  ) as CertificatePublicFactsView;
}

export type ObservationBinding = Pick<Attempt, 'run_id' | 'packet_id' | 'request_id'>;

/** SHA-256 here checks public artifact bytes; signing and verification stay in C. */
export async function observationDetails(
  runId: string,
  manifest: ArtifactManifestEntry,
  content: ArtifactContent,
  binding: ObservationBinding
): Promise<ObservedRunDetails | null> {
  if (binding.run_id !== runId || ![runId, binding.packet_id, binding.request_id].every(value => UUID.test(value))) {
    throw new Error('技术详情需要当前 Run、付款包和请求的完整标识');
  }
  if (
    content.run_id !== runId ||
    manifest.artifact_id !== 'observations' ||
    content.artifact_id !== manifest.artifact_id ||
    content.name !== 'observations.json' ||
    manifest.name !== content.name ||
    content.encoding !== 'base64' ||
    content.sha256 !== manifest.sha256 ||
    !SHA256.test(content.sha256) ||
    !Number.isSafeInteger(content.size_bytes) ||
    content.size_bytes < 0 ||
    content.size_bytes > MAX_BYTES ||
    content.size_bytes !== manifest.size_bytes ||
    content.content_b64.length > Math.ceil(MAX_BYTES / 3) * 4
  )
    throw new Error('观察产物的 Run、名称或摘要与目录不一致');

  const binary = atob(content.content_b64);
  if (binary.length !== content.size_bytes || btoa(binary) !== content.content_b64) {
    throw new Error('观察产物的编码或大小不一致');
  }
  const bytes = Uint8Array.from(binary, character => character.charCodeAt(0));
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  const sha256 = Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join('');
  if (sha256 !== manifest.sha256) throw new Error('观察产物的实际字节摘要不一致');

  const parsed: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  if (!Array.isArray(parsed)) throw new Error('观察产物应为按请求记录的数组');
  const matching = parsed
    .map(record)
    .filter(
      value =>
        value?.run_id === runId && value.packet_id === binding.packet_id && value.request_id === binding.request_id
    );
  if (matching.length === 0) return null;
  if (matching.length !== 1) throw new Error('当前请求存在重复的观察记录');
  const observation = matching[0]!;

  const reasons = record(observation.reason_codes);
  const transport = record(observation.transport);
  const tls = record(transport?.tls);
  const certificate = certificateFacts(tls?.certificate_public_facts);
  const gateway = gatewayContext(observation.gateway_context, binding.request_id);
  if (!reasons) throw new Error('观察产物缺少缺测原因');
  if (!Array.isArray(observation.evidence_refs)) throw new Error('观察产物缺少受控证据引用');
  const evidenceRefs: ObservationEvidenceRef[] = observation.evidence_refs.map(value => {
    const ref = record(value);
    if (
      !ref ||
      typeof ref.kind !== 'string' ||
      !ref.kind ||
      !controlledRef(ref.controlled_ref) ||
      typeof ref.sha256 !== 'string' ||
      !SHA256.test(ref.sha256)
    )
      throw new Error('观察产物的证据引用不合法');
    return { kind: ref.kind, controlled_ref: ref.controlled_ref, sha256: ref.sha256 };
  });
  return {
    run_id: runId,
    packet_id: observation.packet_id as string,
    request_id: observation.request_id as string,
    actual_implementation: implementation(observation.actual_implementation),
    actual_implementation_reason_code: reason(reasons?.actual_implementation),
    gateway_context: gateway,
    gateway_context_reason_code: reason(reasons?.gateway_context),
    certificate_public_facts: certificate,
    certificate_public_key_type_reason_code: reason(reasons?.certificate_public_key_type),
    certificate_verify_algorithm_reason_code: reason(reasons?.certificate_verify_algorithm),
    evidence_refs: evidenceRefs
  };
}
