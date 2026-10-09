// P08 prep-only view contract. P08 S02 will place its implementation behind
// the single web/src/service/pqc/types.ts boundary.
import type {
  AlgorithmManifest,
  AlgorithmSelection,
  ControlledRef,
  EffectiveCapabilities,
  GatewayContext,
  Implementation,
  ItemResult,
  ReasonCode,
  RunEvent,
  RunResult,
  TlsProfile
} from '@/service/pqc/generated/contracts';

/** Presentation context. Populate independently of a saved RunResult.mode. */
export type ViewDisplayMode = 'realtime' | 'history';

/** Narrow projection returned by GET /runs/{run_id} and GET /runs. */
export interface RunSummary {
  run_id: RunResult['run_id'];
  dataset_id: RunResult['config']['dataset_id'];
  dataset_digest: RunResult['config']['dataset_digest'];
  state: RunResult['state'];
  config: RunResult['config'];
  counts: RunResult['counts'];
  created_at: string;
  updated_at: string;
}

export interface CapabilityEntry {
  manifest: AlgorithmManifest;
  capability: EffectiveCapabilities;
}

export interface StartSelection {
  algorithm: AlgorithmSelection;
  tls_profile_id: TlsProfile['id'];
  packet_size: 100;
  fault_plan: 'first-amount-plus-one' | null;
}

/** Public certificate facts copied from the P05 transport evidence record. */
export interface CertificatePublicFactsView {
  server_name?: string;
  public_key_type?: string;
  issuer_signature_algorithm?: string;
  handshake_certificate_verify_algorithm?: string | null;
  handshake_certificate_verify_reason?: string | null;
  server_certificate_der_sha256?: string;
  ca_certificate_der_sha256?: string;
  same_chain_for_both_profiles?: boolean;
}

/** Evidence references present on the same P07 observation record. */
export interface ObservationEvidenceRef {
  kind: string;
  controlled_ref: ControlledRef;
  sha256: string;
}

/** UI projection of one observation, already selected by run_id and packet_id. */
export interface ObservedRunDetails {
  run_id: RunResult['run_id'];
  packet_id: string;
  request_id: string;
  actual_implementation: Implementation | null;
  actual_implementation_reason_code: ReasonCode | null;
  gateway_context: GatewayContext | null;
  gateway_context_reason_code: ReasonCode | null;
  certificate_public_facts: CertificatePublicFactsView | null;
  certificate_public_key_type_reason_code: ReasonCode | null;
  certificate_verify_algorithm_reason_code: ReasonCode | null;
  evidence_refs: ObservationEvidenceRef[];
}

/** View model joins an API summary, optional committed result and real observations. */
export interface RunView {
  summary: RunSummary;
  result: RunResult | null;
  displayMode: ViewDisplayMode;
  /** Current API page only, at most 50 item outcomes; independent of Dataset.items. */
  items: ItemResult[];
  events: RunEvent[];
  acceptanceCurve: RunResult['acceptance_curve'];
  acceptanceCurveReasonCode: ReasonCode | null;
  detailsPacketId: string | null;
  details: ObservedRunDetails | null;
}

/** A complete saved result plus the context in which the UI is showing it. */
export interface ComparedRun {
  result: RunResult;
  displayMode: ViewDisplayMode;
}
