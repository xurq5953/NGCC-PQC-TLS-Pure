/** Single authenticated control API boundary for the PQC views. */
import type { CustomAxiosRequestConfig } from '@sa/axios';
import { ContractBoundaryError, normalizeControl } from '@/service/pqc/generated/boundary';
import { request } from '@/service/request';
import type { Dataset, RunEvent, RunResult, Uuid } from '@/service/pqc/generated/contracts';
import type {
  ArtifactContent,
  ArtifactManifest,
  CapabilitiesResponse,
  CreateRunRequest,
  DatasetItemsPage,
  RunItemsPage,
  RunSummary
} from './types';

/** The shared request baseURL already ends at /api/v1 and owns auth/refresh. */
const CONTROL_ROOT = '/business/pqc/v1';

export interface PqcRequestOptions {
  signal?: AbortSignal;
}

export class PqcControlError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly http_status?: number
  ) {
    super(`${code} · ${message}`);
    this.name = 'PqcControlError';
  }
}

function segment(value: string): string {
  return encodeURIComponent(value);
}

function cancelDeferredToast(error: unknown): void {
  const maybeError = error as { cancelErrorMsg?: () => void } | null | undefined;
  maybeError?.cancelErrorMsg?.();
}

/**
 * Normalize the raw HTTP response exactly once.
 * `flat.data` is already unwrapped by the shared request transform and is
 * camelCase; only `flat.response.status` + `flat.response.data` are canonical.
 */
async function executeControl<T>(config: CustomAxiosRequestConfig, options: PqcRequestOptions = {}): Promise<T> {
  const flat = await request<unknown>({ ...config, ...(options.signal ? { signal: options.signal } : {}) });
  const rawResponse = flat.response;

  if (flat.error) cancelDeferredToast(flat.error);
  if (!rawResponse) {
    throw flat.error ?? new Error('PQC control request returned no HTTP response');
  }

  try {
    return normalizeControl(rawResponse.status, rawResponse.data) as T;
  } catch (error) {
    // Preserve the public business rejection reason after the canonical
    // boundary rejected the response; never turn a rejection into a DTO.
    const envelope = rawResponse.data as {
      code?: unknown;
      msg?: unknown;
      data?: { errorCode?: unknown; error_code?: unknown };
    } | null;
    const exactFailure =
      envelope !== null &&
      typeof envelope === 'object' &&
      Object.keys(envelope).length === 3 &&
      'code' in envelope &&
      'msg' in envelope &&
      'data' in envelope &&
      typeof envelope.code === 'string' &&
      /^\d{4}$/.test(envelope.code) &&
      envelope.code !== '0000' &&
      typeof envelope.msg === 'string';
    if (exactFailure && envelope.code === '4400') {
      const code = envelope.data?.errorCode ?? envelope.data?.error_code;
      if (typeof code === 'string') throw new PqcControlError(code, envelope.msg as string, rawResponse.status);
    }
    if (exactFailure) throw new PqcControlError(envelope.code as string, envelope.msg as string, rawResponse.status);
    if (error instanceof ContractBoundaryError && error.code === 'CONTROL_API_ERROR') {
      throw new ContractBoundaryError(error.code, `${error.message} (HTTP ${rawResponse.status})`, rawResponse.status);
    }
    throw error;
  }
}

const pendingReads = new Map<string, Promise<unknown>>();

async function control<T>(config: CustomAxiosRequestConfig, options: PqcRequestOptions = {}): Promise<T> {
  if (String(config.method ?? 'get').toLowerCase() !== 'get') return executeControl<T>(config, options);
  const key = String(config.url);
  const previous = pendingReads.get(key);
  const current = (async () => {
    if (previous) await previous.catch(() => {});
    if (options.signal?.aborted) throw new DOMException('PQC read scope closed', 'AbortError');
    return executeControl<T>(config, options);
  })();
  pendingReads.set(key, current);
  try {
    return await current;
  } finally {
    if (pendingReads.get(key) === current) pendingReads.delete(key);
  }
}

export function createManagedDatasets(
  data: import('./generated/contracts').ManagedDatasetCreateRequest,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ManagedDatasetCreateResult> {
  return control({ url: `${CONTROL_ROOT}/datasets`, method: 'post', data }, options);
}

export function fetchDatasets(
  page: number,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').DatasetPage> {
  return control({ url: `${CONTROL_ROOT}/datasets`, method: 'get', params: { page, page_size: 20 } }, options);
}

export function fetchDatasetSummary(
  id: string,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').DatasetSummary> {
  return control({ url: `${CONTROL_ROOT}/datasets/${segment(id)}/summary`, method: 'get' }, options);
}

export function deleteDataset(
  id: string,
  options?: PqcRequestOptions
): Promise<{ dataset_id: string; deleted_at: string }> {
  return control({ url: `${CONTROL_ROOT}/datasets/${segment(id)}`, method: 'delete' }, options);
}

export function fetchExperimentOptions(
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ExperimentOptions> {
  return control({ url: `${CONTROL_ROOT}/experiment-options`, method: 'get' }, options);
}

export function previewExperiment(
  data: import('./generated/contracts').ExperimentSelection,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ExperimentPreview> {
  return control({ url: `${CONTROL_ROOT}/experiments/preview`, method: 'post', data }, options);
}

export function createExperiment(
  data: import('./generated/contracts').ExperimentCreateRequest,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ExperimentGroupSummary> {
  return control({ url: `${CONTROL_ROOT}/experiments`, method: 'post', data }, options);
}

export function fetchExperiment(
  id: string,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ExperimentGroupSummary> {
  return control({ url: `${CONTROL_ROOT}/experiments/${segment(id)}`, method: 'get' }, options);
}

export function fetchExperiments(
  page: number,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ExperimentPage> {
  return control({ url: `${CONTROL_ROOT}/experiments`, method: 'get', params: { page, page_size: 20 } }, options);
}

export function fetchExperimentResults(
  id: string,
  page: number,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ExperimentResultPage> {
  return control(
    { url: `${CONTROL_ROOT}/experiments/${segment(id)}/results`, method: 'get', params: { page, page_size: 20 } },
    options
  );
}

export function cancelExperiment(
  id: string,
  options?: PqcRequestOptions
): Promise<import('./generated/contracts').ExperimentGroupSummary> {
  return control({ url: `${CONTROL_ROOT}/experiments/${segment(id)}/cancel`, method: 'post' }, options);
}

export async function isExperimentChild(
  experimentId: string,
  runId: string,
  options?: PqcRequestOptions
): Promise<boolean> {
  for (let page = 1; page <= 10; page += 1) {
    const value = await fetchExperimentResults(experimentId, page, options);
    if (value.items.some(item => item.run_materialized && item.planned_run_id === runId)) return true;
    if (page * 20 >= value.total) break;
  }
  return false;
}

export function fetchCapabilities(options?: PqcRequestOptions): Promise<CapabilitiesResponse> {
  return control({ url: `${CONTROL_ROOT}/capabilities`, method: 'get' }, options);
}

export function generateDataset(data: { n: number; seed: number }, options?: PqcRequestOptions): Promise<Dataset> {
  return control({ url: `${CONTROL_ROOT}/datasets/generate`, method: 'post', data }, options);
}

export function freezeDataset(datasetId: Uuid, options?: PqcRequestOptions): Promise<Dataset> {
  return control({ url: `${CONTROL_ROOT}/datasets/${segment(datasetId)}/freeze`, method: 'post' }, options);
}

export function fetchDataset(datasetId: Uuid, options?: PqcRequestOptions): Promise<Dataset> {
  return control({ url: `${CONTROL_ROOT}/datasets/${segment(datasetId)}`, method: 'get' }, options);
}

export function fetchDatasetItems(
  datasetId: Uuid,
  page: number,
  options?: PqcRequestOptions
): Promise<DatasetItemsPage> {
  return control(
    { url: `${CONTROL_ROOT}/datasets/${segment(datasetId)}/items`, method: 'get', params: { page, page_size: 50 } },
    options
  );
}

/** POST returns RunSummary, not the frozen RunConfig or RunResult. */
export function createRun(data: CreateRunRequest, options?: PqcRequestOptions): Promise<RunSummary> {
  return control({ url: `${CONTROL_ROOT}/runs`, method: 'post', data }, options);
}

/** GET /runs/{run_id} is a live summary projection. */
export function fetchRunSummary(runId: Uuid, options?: PqcRequestOptions): Promise<RunSummary> {
  return control({ url: `${CONTROL_ROOT}/runs/${segment(runId)}`, method: 'get' }, options);
}

export function fetchRunItems(runId: Uuid, page: number, options?: PqcRequestOptions): Promise<RunItemsPage> {
  return control(
    { url: `${CONTROL_ROOT}/runs/${segment(runId)}/items`, method: 'get', params: { page, page_size: 50 } },
    options
  );
}

/** The mounted control route returns RunEvent[] directly, not an event page. */
export function fetchRunEvents(runId: Uuid, afterSeq: number, options?: PqcRequestOptions): Promise<RunEvent[]> {
  return control(
    {
      url: `${CONTROL_ROOT}/runs/${segment(runId)}/events`,
      method: 'get',
      params: { after_seq: afterSeq, limit: 200 }
    },
    options
  );
}

/** Null is a valid response until a committed RunResult is available. */
export function fetchRunResult(runId: Uuid, options?: PqcRequestOptions): Promise<RunResult | null> {
  return control({ url: `${CONTROL_ROOT}/runs/${segment(runId)}/result`, method: 'get' }, options);
}

/** POST returns the current RunSummary projection, not a RunResult. */
export function cancelRun(runId: Uuid, options?: PqcRequestOptions): Promise<RunSummary> {
  return control({ url: `${CONTROL_ROOT}/runs/${segment(runId)}/cancel`, method: 'post' }, options);
}

export function fetchRecentRuns(options?: PqcRequestOptions): Promise<RunSummary[]> {
  return control({ url: `${CONTROL_ROOT}/runs`, method: 'get', params: { limit: 20 } }, options);
}

export function fetchArtifactManifest(runId: Uuid, options?: PqcRequestOptions): Promise<ArtifactManifest> {
  return control({ url: `${CONTROL_ROOT}/runs/${segment(runId)}/artifacts`, method: 'get' }, options);
}

/** Returns a base64 JSON envelope; it is not a binary/blob download. */
export function fetchArtifact(runId: Uuid, artifactId: string, options?: PqcRequestOptions): Promise<ArtifactContent> {
  return control(
    { url: `${CONTROL_ROOT}/runs/${segment(runId)}/artifacts/${segment(artifactId)}`, method: 'get' },
    options
  );
}
