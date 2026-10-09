/** P08 prep-only API/UI types. Shared view contracts stay in the existing draft. */
import type {
  Dataset,
  ItemResult,
  Payment,
  RunResult,
  TlsProfile,
  Uuid
} from '@/service/pqc/generated/contracts';
import type { CapabilityEntry, StartSelection } from '../p08-view-types';

export type { CapabilityEntry, ComparedRun, RunSummary, RunView, StartSelection, ViewDisplayMode } from '../p08-view-types';
export type { CertificatePublicFactsView, ObservationEvidenceRef, ObservedRunDetails } from '../p08-view-types';

/** GET /capabilities composite response. demo_mode describes availability only. */
export interface CapabilitiesResponse {
  algorithms: CapabilityEntry[];
  tls_profiles: TlsProfile[];
  demo_mode: boolean;
}

/** Mounted paged item endpoints return an object wrapper, not a bare array. */
export interface ItemsPage<TItem> {
  page: number;
  page_size: number;
  total: number;
  items: TItem[];
}

export interface RunItemsPage extends ItemsPage<ItemResult> {
  run_id: Uuid;
}

export interface DatasetItemsPage extends ItemsPage<Payment> {
  page: number;
  page_size: 50;
}

/** Dataset metadata held by the view; rows are fetched separately in pages of 50. */
export type DatasetOverview = Omit<Dataset, 'items'>;

/** Public artifact ids and fields match orchestration.artifacts/read_routes. */
export interface ArtifactManifestEntry {
  artifact_id: string;
  name: string;
  size_bytes: number;
  sha256: NonNullable<RunResult['config']['dataset_digest']>;
}

export interface ArtifactManifest {
  run_id: Uuid;
  artifacts: ArtifactManifestEntry[];
}

/** Artifact reads are JSON envelopes containing base64, not binary responses. */
export interface ArtifactContent {
  run_id: Uuid;
  artifact_id: string;
  name: string;
  encoding: 'base64';
  content_b64: string;
  size_bytes: number;
  sha256: ArtifactManifestEntry['sha256'];
}

/** dataset_id is intentionally supplied by the store's current Dataset. */
export type CreateRunRequest = Omit<StartSelection, 'fault_plan'> & {
  dataset_id: Dataset['dataset_id'];
  fault_plan?: NonNullable<StartSelection['fault_plan']>;
};

export const PAGE_SIZE = 50 as const;
export const EVENT_PAGE_SIZE = 200 as const;
export const SUMMARY_POLL_MS = 1_000 as const;
export const EVENT_POLL_MS = 4_000 as const;
