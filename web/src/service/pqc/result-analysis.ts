import type { ExperimentResultEntry, ExperimentResultPage } from './generated/contracts';

export type ResultMetric = 'batch' | 'throughput' | 'sign' | 'verify' | 'tls';
export type ResultOrder = 'ordinal' | 'ascending' | 'descending';

export const RESULT_COLORS = ['#3159b8', '#138c84', '#c78a25', '#8761b8', '#bf647b', '#547a94'];

/** Preserve every Run, including repeated signature/TLS pairs; display labels are never identity keys. */
export function resultHeatmap(
  scope: ExperimentResultEntry[],
  observations: ExperimentResultEntry[]
): {
  columns: { key: string; label: string; group: string }[];
  rows: {
    key: string;
    algorithm: string;
    parameterSet: string;
    implementation: string;
    cells: ExperimentResultEntry[][];
  }[];
  hasDuplicates: boolean;
} {
  const rowKey = (entry: ExperimentResultEntry): string =>
    JSON.stringify([
      entry.signature.selection.algorithm_id,
      entry.signature.selection.parameter_set_id,
      entry.signature.selection.implementation_id
    ]);
  const columns = [
    ...new Map(
      scope.map(entry => [
        entry.key_establishment.key_establishment_id,
        {
          key: entry.key_establishment.key_establishment_id,
          label: entry.key_establishment.label,
          group: entry.key_establishment.expected_group
        }
      ])
    ).values()
  ];
  const cells = new Map<string, ExperimentResultEntry[]>();
  for (const entry of observations) {
    const key = JSON.stringify([rowKey(entry), entry.key_establishment.key_establishment_id]);
    const runs = cells.get(key) ?? [];
    runs.push(entry);
    cells.set(key, runs);
  }
  const rows = [...new Map(scope.map(entry => [rowKey(entry), entry])).entries()].map(([key, entry]) => ({
    key,
    algorithm: entry.signature.selection.algorithm_id,
    parameterSet: entry.signature.selection.parameter_set_id,
    implementation: entry.signature.selection.implementation_id,
    cells: columns.map(column =>
      (cells.get(JSON.stringify([key, column.key])) ?? []).sort((a, b) => a.ordinal - b.ordinal)
    )
  }));
  return { columns, rows, hasDuplicates: [...cells.values()].some(runs => runs.length > 1) };
}

/** Values are per Run. Local compute is converted from ns to ms, never summed with TLS observations. */
export function resultMetric(row: ExperimentResultEntry, metric: ResultMetric): number | null {
  const result = row.result;
  if (!result) return null;
  let value: number | null;
  if (metric === 'throughput') value = result.accepted_throughput;
  else if (metric === 'batch') value = result.timings.batch_elapsed_ms;
  else if (metric === 'tls') value = result.timings.tls_phase_observed_ms;
  else {
    const nanoseconds = metric === 'sign' ? result.timings.sign_compute_ns : result.timings.verify_compute_ns;
    value = nanoseconds === null ? null : nanoseconds / 1_000_000;
  }
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

export function resultMetricReason(row: ExperimentResultEntry, metric: ResultMetric): string | null {
  if (!row.result) return row.result_reason_code ?? row.materialization_error?.message ?? null;
  if (metric === 'throughput') return row.result.throughput_reason_code;
  const key = {
    batch: 'batch_elapsed_ms',
    sign: 'sign_compute_ns',
    verify: 'verify_compute_ns',
    tls: 'tls_phase_observed_ms'
  } as const;
  return row.result.timings.reason_codes[key[metric]];
}

export function isChartResult(row: ExperimentResultEntry): boolean {
  return (
    row.run_materialized &&
    row.result !== null &&
    ['COMPLETED', 'COMPLETED_WITH_REJECTIONS'].includes(row.result.state) &&
    row.observations_reason_code !== 'PROFILE_MISMATCH'
  );
}

export function resultDatasetKey(row: ExperimentResultEntry): string {
  return row.dataset.dataset_digest ?? `id:${row.dataset.dataset_id}`;
}

/** Separate runs whose environment or fixed measurement controls differ. */
export function resultConditionKey(row: ExperimentResultEntry): string | null {
  if (!row.result) return null;
  const { config, environment_digest: environment } = row.result;
  const profile = config.tls_profile;
  return JSON.stringify([
    environment,
    config.generator_version,
    config.packet_size,
    config.threads,
    config.concurrency,
    config.connection_policy,
    config.connect_timeout_s,
    config.packet_timeout_s,
    config.run_timeout_s,
    config.timing_policy,
    profile.expected_cert_public_key_type,
    profile.cipher_policy,
    profile.tls_version,
    profile.http_version,
    profile.session_resumption,
    profile.early_data,
    profile.verify_hostname,
    profile.verify_peer,
    profile.ca_ref,
    profile.server_name,
    profile.source_build_evidence
  ]);
}

export function orderedResults(
  rows: ExperimentResultEntry[],
  metric: ResultMetric,
  order: ResultOrder
): ExperimentResultEntry[] {
  return [...rows].sort((a, b) => {
    if (order === 'ordinal') return a.ordinal - b.ordinal;
    const left = resultMetric(a, metric);
    const right = resultMetric(b, metric);
    if (left === null) return right === null ? a.ordinal - b.ordinal : 1;
    if (right === null) return -1;
    const direction = order === 'ascending' ? 1 : -1;
    return direction * (left - right) || a.ordinal - b.ordinal;
  });
}

/** Read a complete group, using the already authenticated current page as a seed. */
export async function collectResultPages(
  seed: ExperimentResultPage,
  readPage: (page: number) => Promise<ExperimentResultPage>,
  signal: AbortSignal,
  progress?: (count: number) => void
): Promise<ExperimentResultEntry[]> {
  if (signal.aborted) throw new DOMException('Results read aborted', 'AbortError');
  const rows = new Map<string, ExperimentResultEntry>();
  const totalPages = Math.ceil(seed.total / seed.page_size);
  for (let number = 1; number <= totalPages; number += 1) {
    if (signal.aborted) throw new DOMException('Results read aborted', 'AbortError');
    const page = number === seed.page ? seed : await readPage(number);
    if (signal.aborted) throw new DOMException('Results read aborted', 'AbortError');
    if (page.page !== number || page.page_size !== seed.page_size || page.total !== seed.total)
      throw new Error('RESULT_PAGE_CHANGED');
    for (const row of page.items) rows.set(row.case_id, row);
    progress?.(rows.size);
  }
  if (rows.size !== seed.total) throw new Error('RESULT_PAGE_INCOMPLETE');
  return [...rows.values()].sort((a, b) => a.ordinal - b.ordinal);
}

export function resultCsv(rows: ExperimentResultEntry[]): string {
  const cell = (value: string | number | null | undefined): string => {
    const raw = String(value ?? '');
    const safe = typeof value === 'string' && /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
    return `"${safe.replaceAll('"', '""')}"`;
  };
  const headers = [
    'case_id',
    'run_id',
    'dataset',
    'dataset_digest',
    'scenario',
    'algorithm',
    'parameter_set',
    'requested_implementation',
    'actual_implementation',
    'tls_key_establishment',
    'observed_groups',
    'state',
    'batch_ms',
    'accepted_per_second',
    'sign_ms',
    'verify_ms',
    'tls_phase_observed_ms',
    'accepted',
    'rejected',
    'unknown',
    'not_sent',
    'result_reason',
    'observations_reason',
    'environment_digest',
    'batch_reason',
    'throughput_reason',
    'sign_reason',
    'verify_reason',
    'tls_reason'
  ];
  const data = rows.map(row => [
    row.case_id,
    row.planned_run_id,
    row.dataset.display_name,
    row.dataset.dataset_digest,
    row.scenario,
    row.signature.selection.algorithm_id,
    row.signature.selection.parameter_set_id,
    row.signature.selection.implementation_id,
    row.signature.capability.actual_implementation,
    row.key_establishment.label,
    row.observed_groups?.join(' / '),
    row.run_state ?? row.phase,
    resultMetric(row, 'batch'),
    resultMetric(row, 'throughput'),
    resultMetric(row, 'sign'),
    resultMetric(row, 'verify'),
    resultMetric(row, 'tls'),
    row.counts?.accepted,
    row.counts?.rejected,
    row.counts?.unknown,
    row.counts?.not_sent,
    row.result_reason_code,
    row.observations_reason_code,
    row.result?.environment_digest,
    resultMetricReason(row, 'batch'),
    resultMetricReason(row, 'throughput'),
    resultMetricReason(row, 'sign'),
    resultMetricReason(row, 'verify'),
    resultMetricReason(row, 'tls')
  ]);
  return '\uFEFF' + [headers, ...data].map(row => row.map(cell).join(',')).join('\r\n');
}
