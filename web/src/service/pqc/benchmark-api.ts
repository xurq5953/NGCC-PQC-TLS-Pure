/** Benchmark requests use the shared request and strict response boundary. */
import type { CustomAxiosRequestConfig } from '@sa/axios';
import { getToken } from '@/store/modules/auth/shared';
import { localStg } from '@/utils/storage';
import type { AlgorithmSelection } from './generated/contracts';
import { control as requestControl } from './control-api';
import type { PqcRequestOptions } from './control-api';

const root = '/api/pqc/v1/bench';
// Keep HTTP deadlines separate from the worker's runtime preparation.
const config = { baseURL: '/', timeout: 60_000 };

function control<T>(request: CustomAxiosRequestConfig, scope?: PqcRequestOptions) {
  if (getToken()) return requestControl<T>(request, scope);

  let guestToken = localStg.get('benchmarkGuestToken');
  if (!guestToken || !/^[0-9a-f]{64}$/.test(guestToken)) {
    const bytes = crypto.getRandomValues(new Uint8Array(32));
    guestToken = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
    localStg.set('benchmarkGuestToken', guestToken);
  }

  return requestControl<T>(
    { ...request, headers: { ...request.headers, 'X-Benchmark-Guest-Token': guestToken } },
    scope
  );
}
export interface Choice {
  topology?: string | null;
  id: string;
  label: string;
  available: boolean;
  native_available?: boolean;
  collection?: string;
  reason?: string | null;
  runtime_issue?: string | null;
  family?: string;
  parameter_set?: string;
  security_level?: number | null;
  claimed_security_bits?: number | null;
  claimed_quantum_security_bits?: number | null;
  security_bits?: number | null;
  quantum_security_bits?: number | null;
  security_strengths?: {
    model: string;
    classical_bits?: number;
    quantum_bits?: number;
    value?: number;
    unit?: string;
  }[];
  security_level_basis?: string | null;
  modes?: ('pure_pqc' | 'hybrid')[];
  classical_groups?: string[];
  uses_iccs?: boolean;
  hash_backend?: string;
  validation_status?: 'experimental' | 'verified' | 'unavailable';
  implementation_source?: 'native' | 'shared-module';
  implementation_version?: string;
  algorithm_standard?: string | null;
}
export type AdaptationStatus = 'pass' | 'fail' | 'blocked' | 'not_run';
export interface NetworkProfileChoice extends Choice {
  delay_ms_per_direction?: number;
  rate_mbit_per_direction?: number | null;
  loss_percent_per_direction?: number;
}
export interface TlsBackendChoice extends Choice {
  backend_version?: string;
  liboqs_version?: string;
  oqs_provider_version?: string;
  key_establishments?: Choice[];
  tls_authentications?: Choice[];
  verified_pairs?: { key_establishment_id: string; tls_authentication_id: string }[];
}
export interface NgccAlgorithm {
  id: string;
  family: string;
  kind: 'signature' | 'kem';
  hash_variant: string;
  primitive_status: AdaptationStatus;
  evp_status: AdaptationStatus;
  tls_status: AdaptationStatus;
  fullchain_status: 'pass' | 'not_run';
  available: boolean;
  blocked_reason: string | null;
}
export interface TransferWorkload {
  item_bytes: number;
  request_count: number;
  items_per_request: number;
  connection_policy: 'fresh' | 'single_keepalive' | 'fixed_keepalive_pool';
  pool_size: number;
}
export interface Options {
  workload_presets?: { preset_id: string; workload: TransferWorkload }[];
  workload_limits?: { requests: number; deadline_seconds: number };
  tls_backends?: TlsBackendChoice[];
  signatures: Choice[];
  key_establishments: Choice[];
  tls_authentications: Choice[];
  network_profiles: NetworkProfileChoice[];
  ngcc_algorithms?: NgccAlgorithm[];
  limits: { repeats: number; repetitions: number };
}
export interface Draft {
  spec_version: 'tls-benchmark-v1';
  sampling_policy: 'successful_repeats' | 'planned_cycles';
  workload?: TransferWorkload;
  tls_mode?: 'pure_pqc' | 'hybrid';
  tls_backend_id?: string;
  security_level?: number;
  classical_group?: string | null;
  dataset: { source: 'auto' | 'existing'; dataset_id: string | null };
  key_establishment_ids: string[];
  tls_authentication_ids: string[];
  network_profile_ids: string[];
  repetitions: number;
}
export interface Dataset {
  workload_profile_id?: string;
  workload_profile?: TransferWorkload;
  dataset_id: string;
  display_name: string;
  item_count: number;
  raw_bytes: number;
  generator_version: string;
  seed: number | null;
  dataset_digest: string;
  created_at: string;
  deleted_at: string | null;
}
export interface Page<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
}
export interface TlsCryptoCpu {
  schema_version: 'tls-crypto-cpu-v1';
  source: 'instrumented_tls_handshake';
  clock: 'CLOCK_THREAD_CPUTIME_ID';
  scope: 'evp_operation_boundary' | 'eal_operation_boundary';
  kem_scope: 'pure_pqc' | 'hybrid_combined';
  trace_status: string;
  handshake_trace_id: string | null;
  identity: { group_id: string; case_id: string; repeat_index: number; request_id: string };
  backend: string | null;
  algorithms: Record<string, string | null>;
  implementations: Record<string, unknown>;
  client: {
    hybrid_keygen_cpu_ns?: string | null;
    hybrid_decaps_cpu_ns?: string | null;
    kem_keygen_cpu_ns: string | null;
    kem_decaps_cpu_ns: string | null;
    tls_certverify_verify_cpu_ns: string | null;
  };
  server: {
    kem_encaps_cpu_ns: string | null;
    tls_certverify_sign_cpu_ns: string | null;
    hybrid_encaps_cpu_ns?: string | null;
  };
  operation_counts: Record<string, number>;
  missing_reasons: Record<string, string>;
}
export interface BenchmarkSample extends Record<string, unknown> {
  sampling_policy?: Draft['sampling_policy'];
  tls_crypto_cpu?: TlsCryptoCpu | null;
}
export interface Preview {
  can_execute: boolean;
  case_count: number;
  planned_repeats: number;
  planned_messages: number;
}
export interface StageBreakdown {
  repeat_index: number | null;
  total_ms: number;
  operations_ms: Partial<Record<'keygen' | 'sign' | 'verify' | 'encaps' | 'decaps' | 'derive', number>>;
  transport_ms: Record<string, number>;
  other_ms: number | null;
}
export interface Summary {
  confirmation_rate?: number | null;
  attempt_success_rate?: number | null;
  cycle_success_rate?: number | null;
  workload_profile?: TransferWorkload & { id: string; item_count: number; execution_version: string };
  planned_count?: number;
  planned_requests?: number;
  completed_requests?: number | null;
  request_counts_reason?: string | null;
  single_cycle_elapsed_ms?: number | null;
  skipped_requests?: number;
  partial?: number;
  raw_payload_bytes?: number;
  http_request_body_bytes?: number | null;
  http_response_body_bytes?: number | null;
  effective_request_rate?: number | null;
  tls_crypto_cpu?: {
    source: string;
    clock: string;
    scope: string;
    kem_scope?: 'pure_pqc' | 'hybrid_combined';
    trace_status: string;
    missing_reasons: Record<string, string>;
  };
  stage_breakdown?: Partial<Record<'p50' | 'p95', StageBreakdown | null>>;
  metrics: Record<
    string,
    {
      count: number;
      p50: number | string | null;
      p95: number | string | null;
      unit: string;
      scope: string;
      small_sample: boolean;
      reason: string | null;
    }
  >;
  success_rate_denominator: number;
  throughput_reason: string | null;
  planned_repeats: number;
  started_repeats: number;
  statistical_repeats?: number;
  excluded_attempts?: number;
  statistics_scope?: string;
  success: number;
  failed: number;
  timeout: number;
  cancelled: number;
  not_run: number;
  confirmed_count: number;
  success_rate: number | null;
  confirmed_throughput: number | null;
}
export interface Case {
  error?: { error_code: string; message: string; stage: string };
  signature_label?: string;
  kem_label?: string;
  relative_elapsed: number | null;
  relative_elapsed_reason: string | null;
  topology: string;
  tls_profile: Record<string, unknown>;
  case_id: string;
  signature?: AlgorithmSelection;
  key_establishment_id: string;
  tls_authentication_id: string;
  network_profile_id: string;
  network_profile?: {
    delay_ms_per_direction?: number;
    loss_percent_per_direction?: number;
    rate_mbit_per_direction?: number | null;
  };
  summary: Summary;
}
export interface Group {
  group_id: string;
  status: string;
  progress?: {
    phase: string;
    percent: number;
    completed_repeats: number;
    total_repeats: number;
    attempted_repeats?: number;
    failed_attempts?: number;
  };
  current: { repeat_index: number } | null;
  error: { error_code: string; message: string } | null;
  summary: Summary;
  cases: Case[];
  config: {
    draft: Draft;
    dataset: Dataset;
    method: string;
    environment?: {
      tls_preparation_failures?: {
        profile_id: string;
        tls_authentication_id: string;
        key_establishment_id: string;
        attempt_index: number;
        stage: string;
        error: { error_code: string; message: string };
      }[];
    };
  };
}
export interface History {
  group_id: string;
  created_at: string;
  status: string;
  case_count: number;
  planned_repeats: number;
}
export const options = (scope?: PqcRequestOptions) => control<Options>({ ...config, url: `${root}/options` }, scope);
export const datasets = (page = 1, q = '', scope?: PqcRequestOptions) =>
  control<Page<Dataset>>({ ...config, url: `${root}/datasets`, params: { page, q } }, scope);
export const dataset = (id: string, page = 1, scope?: PqcRequestOptions) =>
  control<Page<{ item_index: number; raw_bytes: number; payload_b64: string }> & { metadata: Dataset }>(
    { ...config, url: `${root}/datasets/${encodeURIComponent(id)}`, params: { page } },
    scope
  );
export const createDataset = (name: string, items?: string[], application_metadata?: Record<string, unknown>) =>
  control<Dataset>({
    ...config,
    url: `${root}/datasets`,
    method: 'post',
    data: {
      source: items ? 'encoded' : 'auto',
      name,
      items: items ?? null,
      application_metadata: application_metadata ?? null
    }
  });
export const removeDataset = (id: string) =>
  control<{ deleted_at: string }>({ ...config, url: `${root}/datasets/${encodeURIComponent(id)}`, method: 'delete' });
export const preview = (draft: Draft, scope?: PqcRequestOptions) =>
  control<Preview>({ ...config, url: `${root}/preview`, method: 'post', data: draft }, scope);
export const create = (client_request_id: string, draft: Draft) =>
  control<{ group_id: string; status: string }>({
    ...config,
    url: `${root}/experiments`,
    method: 'post',
    data: { client_request_id, draft }
  });
export const group = (id: string, scope?: PqcRequestOptions, baseline_case_id?: string | null) =>
  control<Group>(
    {
      ...config,
      url: `${root}/experiments/${encodeURIComponent(id)}`,
      params: { baseline_case_id: baseline_case_id ?? undefined }
    },
    scope
  );
export const exportGroup = (id: string, representation: 'csv' | 'json') =>
  control<{ filename: string; content_type: string; content: string }>({
    ...config,
    url: `${root}/experiments/${encodeURIComponent(id)}`,
    params: { representation }
  });
export const history = (page = 1, scope?: PqcRequestOptions) =>
  control<Page<History>>({ ...config, url: `${root}/experiments`, params: { page } }, scope);
export const samples = (id: string, page = 1, scope?: PqcRequestOptions, case_id?: string | null, page_size?: number) =>
  control<Page<BenchmarkSample>>(
    {
      ...config,
      url: `${root}/experiments/${encodeURIComponent(id)}/samples`,
      params: { page, case_id: case_id ?? undefined, page_size }
    },
    scope
  );
export const cancel = (id: string) =>
  control<unknown>({ ...config, url: `${root}/experiments/${encodeURIComponent(id)}/cancel`, method: 'post' });
