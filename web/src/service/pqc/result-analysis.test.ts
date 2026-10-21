import { describe, expect, it, vi } from 'vitest';
import type { ExperimentResultEntry, ExperimentResultPage } from '@/service/pqc/generated/contracts';
import {
  collectResultPages,
  isChartResult,
  orderedResults,
  resultConditionKey,
  resultDatasetKey,
  resultHeatmap,
  resultMetric
} from '@/service/pqc/result-analysis';

function observation(ordinal = 1): ExperimentResultEntry {
  return {
    case_id: `case-${ordinal}`,
    planned_run_id: `run-${ordinal}`,
    ordinal,
    counts: null,
    materialization_error: null,
    observed_groups: ['X25519'],
    phase: 'READY',
    run_state: 'COMPLETED',
    result_reason_code: null,
    scenario: 'normal',
    dataset: { dataset_id: 'dataset-a', dataset_digest: 'digest-a' },
    signature: {
      selection: { algorithm_id: 'ML-DSA', parameter_set_id: 'ML-DSA-44', implementation_id: 'ref' },
      capability: { actual_implementation: 'ref' }
    },
    key_establishment: { key_establishment_id: 'tls-a', label: 'TLS group', expected_group: 'X25519' },
    run_materialized: true,
    observations_reason_code: null,
    result: {
      state: 'COMPLETED',
      accepted_throughput: 50,
      environment_digest: 'environment-a',
      config: { packet_size: 100, threads: 1, concurrency: 1, tls_profile: {} },
      timings: {
        batch_elapsed_ms: 2000,
        sign_compute_ns: 1_250_000,
        verify_compute_ns: null,
        tls_phase_observed_ms: 12.5
      }
    }
  } as ExperimentResultEntry;
}

function page(number: number, total = 36): ExperimentResultPage {
  return {
    page: number,
    page_size: 20,
    total,
    items: Array.from({ length: Math.min(20, Math.max(0, total - (number - 1) * 20)) }, (_, index) =>
      observation((number - 1) * 20 + index + 1)
    )
  };
}

describe('experiment results: measurement semantics', () => {
  it('converts local ns to ms while preserving missing observations and measured zero', () => {
    const row = observation();
    expect(resultMetric(row, 'sign')).toBe(1.25);
    expect(resultMetric(row, 'tls')).toBe(12.5);
    expect(resultMetric(row, 'verify')).toBeNull();
    row.result!.timings.sign_compute_ns = 0;
    expect(resultMetric(row, 'sign')).toBe(0);
    row.result!.timings.batch_elapsed_ms = Number.NaN;
    expect(resultMetric(row, 'batch')).toBeNull();
    row.result = null;
    expect(resultMetric(row, 'throughput')).toBeNull();
  });

  it('does not chart partial failures or TLS bindings that differ from the selected profile', () => {
    const row = observation();
    expect(isChartResult(row)).toBe(true);
    row.result!.state = 'FAILED';
    expect(isChartResult(row)).toBe(false);
    row.result!.state = 'COMPLETED';
    row.observations_reason_code = 'PROFILE_MISMATCH';
    expect(isChartResult(row)).toBe(false);
  });

  it('keeps incomparable environments and fixed controls apart, without treating missing digests as equal', () => {
    const first = observation();
    const other = structuredClone(first);
    expect(resultConditionKey(first)).toBe(resultConditionKey(other));
    other.result!.environment_digest = 'environment-b';
    expect(resultConditionKey(first)).not.toBe(resultConditionKey(other));
    other.result!.environment_digest = 'environment-a';
    other.result!.config.packet_size = 1;
    expect(resultConditionKey(first)).not.toBe(resultConditionKey(other));
    first.dataset.dataset_digest = null;
    other.dataset.dataset_digest = null;
    other.dataset.dataset_id = 'dataset-b';
    expect(resultDatasetKey(first)).not.toBe(resultDatasetKey(other));
  });

  it('sorts actual metrics and leaves missing values at the end in either direction', () => {
    const first = observation(1);
    const second = observation(2);
    const missing = observation(3);
    first.result!.timings.batch_elapsed_ms = 20;
    second.result!.timings.batch_elapsed_ms = 10;
    missing.result!.timings.batch_elapsed_ms = null;
    expect(orderedResults([missing, first, second], 'batch', 'ascending').map(row => row.ordinal)).toEqual([2, 1, 3]);
    expect(orderedResults([missing, first, second], 'batch', 'descending').map(row => row.ordinal)).toEqual([1, 2, 3]);
  });
});

describe('experiment results: heatmap identities', () => {
  it('keeps same-label TLS configurations distinct and preserves separate Runs in a repeated cell', () => {
    const first = observation(1);
    const repeat = observation(2);
    const otherTls = observation(3);
    otherTls.key_establishment.key_establishment_id = 'tls-b';
    const matrix = resultHeatmap([first, repeat, otherTls], [first, repeat, otherTls]);
    expect(matrix.columns.map(column => column.key)).toEqual(['tls-a', 'tls-b']);
    expect(matrix.rows).toHaveLength(1);
    expect(matrix.rows[0].cells[0].map(entry => entry.case_id)).toEqual(['case-1', 'case-2']);
    expect(matrix.rows[0].cells[1].map(entry => entry.case_id)).toEqual(['case-3']);
    expect(matrix.hasDuplicates).toBe(true);
  });

  it('retains planned axes and empty cells without fabricating zero-valued observations', () => {
    const measured = observation(1);
    const missing = observation(2);
    missing.key_establishment.key_establishment_id = 'tls-missing';
    missing.result = null;
    const otherSignature = observation(3);
    otherSignature.signature.selection.implementation_id = 'alternative';
    const matrix = resultHeatmap([measured, missing, otherSignature], [measured]);
    expect(matrix.columns).toHaveLength(2);
    expect(matrix.rows).toHaveLength(2);
    expect(matrix.rows[0].cells[1]).toEqual([]);
    expect(matrix.rows[1].cells).toEqual([[], []]);
    expect(matrix.rows[0].cells[0][0]).toBe(measured);
  });
});

describe('experiment results: complete group reads', () => {
  it('reads all 36 cases and reuses the authenticated page already in the store', async () => {
    const read = vi.fn(async number => page(number));
    const rows = await collectResultPages(page(1), read, new AbortController().signal);
    expect(read).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledWith(2);
    expect(rows).toHaveLength(36);
    expect(rows.at(-1)?.ordinal).toBe(36);
  });

  it('does not publish a partial experiment when a page is missing or totals change', async () => {
    await expect(
      collectResultPages(page(1), async () => ({ ...page(2), items: [] }), new AbortController().signal)
    ).rejects.toThrow('RESULT_PAGE_INCOMPLETE');
    await expect(collectResultPages(page(1), async () => page(2, 35), new AbortController().signal)).rejects.toThrow(
      'RESULT_PAGE_CHANGED'
    );
  });

  it('rejects late responses after switching away from an experiment', async () => {
    const controller = new AbortController();
    let resolve: (value: ExperimentResultPage) => void = () => {};
    const read = () =>
      new Promise<ExperimentResultPage>(done => {
        resolve = done;
      });
    const pending = collectResultPages(page(1), read, controller.signal);
    controller.abort();
    resolve(page(2));
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  });
});
