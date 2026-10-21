/** Optional legacy control API reads and explicit read-only rejections. */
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
import { control } from './control-api';
import type { PqcRequestOptions } from './control-api';
export { PqcControlError } from './control-api';
export type { PqcRequestOptions } from './control-api';
const CONTROL_ROOT = '/business/pqc/v1';
function segment(value: string): string {
  return encodeURIComponent(value);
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
