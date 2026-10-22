// Generated from contracts/v1/schema.json; sha256: 0ee8e08ee15570b146a18245d3e2ff948b13f828ce49b001d1385ea04d737f2e

// Regenerate with tools/contracts/generate_types.py.



export type AlgorithmManifestKeyFormatInline = {
  "ciphertext": string | null;
  "private_key": string | null;
  "public_key": string | null;
  "signature": string | null;
};

export type AlgorithmManifestLengthBoundsInline = {
  "ciphertext_max_bytes": number | null;
  "private_key_max_bytes": number | null;
  "public_key_max_bytes": number | null;
  "signature_max_bytes": number | null;
};

export type AlgorithmManifestSecurityClaimAnyOf1Inline = {
  "claim": string;
  "source_ref": ControlledRef;
};

export type ExperimentOptionsLimitsInline = {
  "cases": number;
  "datasets": number;
  "item_executions": number;
};

export type ExperimentOptionsScenariosItemsInline = {
  "available": boolean;
  "id": string;
  "reason": string | null;
};

export type KeyEstablishmentOptionKemAnyOf0Inline = {
  "algorithm_id": AlgorithmId;
  "parameter_set_id": AlgorithmId;
};

export type PaymentPacketRecordsItemsInline = {
  "payload_b64": PayloadB64;
  "payment_id": EntityId;
  "signature_b64": SignatureB64;
};

export type RunContextAllowedRecordsItemsInline = {
  "payment_id": EntityId;
  "record_digest": Sha256;
};

export type RunResultAcceptanceCurveItemsInline = {
  "elapsed_ms": number;
  "unique_accepted": Count;
};

export type TlsProfileSourceBuildEvidenceArtifactSha256Inline = {
  "curl": Sha256;
  "nginx": Sha256;
  "openssl": Sha256;
};

export type TlsProfileSourceBuildEvidenceInline = {
  "artifact_sha256": TlsProfileSourceBuildEvidenceArtifactSha256Inline;
  "build_id": ControlledRef;
  "evidence_ref": ControlledRef;
  "evidence_sha256": Sha256;
  "source_commits": TlsProfileSourceBuildEvidenceSourceCommitsInline;
};

export type TlsProfileSourceBuildEvidenceSourceCommitsInline = {
  "curl": string;
  "liboqs": string;
  "nginx": string;
  "openssl": string;
  "oqs_provider": string;
};

export type VerifiedPacketRejectionsItemsInline = {
  "payment_id": EntityId;
  "reason_code": ReasonCode;
};

export type AcceptanceResult = {
  "item": ItemResult;
  "run_id": Uuid;
  "schema_version": SchemaVersion;
};

export type AlgorithmManifest = {
  "algorithm_id": AlgorithmId;
  "backend": Backend;
  "entrypoint_id": ControlledRef;
  "implementation_id": AlgorithmId;
  "key_format": AlgorithmManifestKeyFormatInline;
  "kind": AlgorithmKind;
  "length_bounds": AlgorithmManifestLengthBoundsInline;
  "length_reason_code": ReasonCode;
  "license": string;
  "operations": Array<Operation>;
  "parameter_set_id": AlgorithmId;
  "registration_id": string;
  "required_cpu_features": Array<string>;
  "schema_version": SchemaVersion;
  "security_claim": null | AlgorithmManifestSecurityClaimAnyOf1Inline;
  "signature_length_mode": SignatureLengthMode | null;
  "source_commit": string;
  "upstream": string;
};

export type AlgorithmSelection = {
  "algorithm_id": AlgorithmId;
  "implementation_id": AlgorithmId;
  "parameter_set_id": AlgorithmId;
};

export type Attempt = {
  "attempt_id": Uuid;
  "duplicate": boolean;
  "ended_at": Timestamp | null;
  "http_status": number | null;
  "packet_id": Uuid;
  "payment_ids": Array<EntityId>;
  "reason_code": ReasonCode;
  "request_id": Uuid;
  "run_id": Uuid;
  "started_at": Timestamp;
  "state": AttemptState;
};

export type ComputeTimingReasons = {
  "sign_compute_ns": ReasonCode;
  "verify_compute_ns": ReasonCode;
};

export type Counts = {
  "accepted": Count;
  "duplicate_attempts": number;
  "not_sent": Count;
  "pending": Count;
  "rejected": Count;
  "total": Count;
  "unknown": Count;
};

export type CryptoKeyRefs = {
  "private_key_ref": ControlledRef;
  "public_key_ref": ControlledRef;
};

export type CryptoResult = {
  "algorithm_id": AlgorithmId;
  "error": Error | null;
  "exit_code": 0 | 2 | 3 | 4;
  "implementation_id": AlgorithmId;
  "items": Array<CryptoResultItem>;
  "key_refs": CryptoKeyRefs | null;
  "native_wall_ms": ObservedMs;
  "native_wall_reason_code": ReasonCode;
  "operation": Operation;
  "parameter_set_id": AlgorithmId;
  "schema_version": SchemaVersion;
  "shared_secret_length": number | null;
  "shared_secret_match": boolean | null;
  "status": "PROCESSED" | "ERROR";
  "task_id": Uuid;
};

export type CryptoResultItem = {
  "buffer_capacity": number | null;
  "message_ref": ControlledRef | null;
  "reason_code": ReasonCode;
  "sign_compute_ns": ComputeNs;
  "signature_actual_length": number | null;
  "signature_ref": ControlledRef | null;
  "timing_reasons": ComputeTimingReasons;
  "valid": boolean | null;
  "verify_compute_ns": ComputeNs;
};

export type CryptoTask = {
  "algorithm_id": AlgorithmId;
  "ciphertext_ref": ControlledRef | null;
  "implementation_id": AlgorithmId;
  "iterations": number | null;
  "key_ref": ControlledRef | null;
  "message_refs": Array<ControlledRef>;
  "operation": Operation;
  "output_refs": Array<ControlledRef>;
  "parameter_set_id": AlgorithmId;
  "schema_version": SchemaVersion;
  "signature_refs": Array<ControlledRef>;
  "task_id": Uuid;
};

export type Dataset = {
  "created_at": Timestamp;
  "currency": "CNY";
  "dataset_digest": Sha256 | null;
  "dataset_id": Uuid;
  "generator_version": string;
  "items": Array<Payment>;
  "schema_version": SchemaVersion;
  "seed": number;
  "state": DatasetState;
};

export type DatasetPage = {
  "items": Array<DatasetSummary>;
  "page": number;
  "page_size": number;
  "total": number;
};

export type DatasetSummary = {
  "active_reference_count": number;
  "control_contract_version": "1.1.0";
  "created_at": Timestamp;
  "dataset_digest": Sha256 | null;
  "dataset_id": Uuid;
  "deleted_at": Timestamp | null;
  "display_name": string;
  "generator_version": string;
  "item_count": number;
  "needs_freeze": boolean;
  "run_count": number;
  "seed": number;
  "state": DatasetState;
};

export type EffectiveCapabilities = {
  "actual_implementation": Implementation;
  "algorithm_id": AlgorithmId;
  "available": boolean;
  "binary_sha256": Sha256 | null;
  "build_id": ControlledRef | null;
  "built": boolean;
  "declared": boolean;
  "implementation_evidence": ControlledRef | null;
  "implementation_id": AlgorithmId;
  "parameter_set_id": AlgorithmId;
  "reason_code": ReasonCode;
  "requested_implementation": Implementation;
  "runtime_compatible": boolean;
  "schema_version": SchemaVersion;
  "selftest_passed": boolean;
};

export type Error = {
  "error_code": "INVALID_JSON" | "DUPLICATE_JSON_KEY" | "SCHEMA_INVALID" | "UNKNOWN_FIELD" | "INVALID_ENCODING" | "INVALID_BASE64" | "INVALID_ID" | "INVALID_AMOUNT" | "INVALID_PURPOSE" | "LIMIT_EXCEEDED" | "TRAILING_BYTES" | "KEY_REF_INVALID" | "DATASET_NOT_FROZEN" | "DATASET_CONFLICT" | "CONTENT_CONFLICT" | "RUN_CONTEXT_MISMATCH" | "RUN_NOT_FOUND" | "UNAUTHORIZED" | "PROFILE_MISMATCH" | "PROFILE_UNVERIFIED" | "TLS_CERTIFICATE_ERROR" | "TLS_HANDSHAKE_FAILED" | "TLS_TRANSPORT_ERROR" | "NATIVE_INPUT_INVALID" | "NATIVE_UNAVAILABLE" | "NATIVE_FAILURE" | "NATIVE_TIMEOUT" | "IMPLEMENTATION_UNAVAILABLE" | "IMPLEMENTATION_UNVERIFIED" | "CPU_INCOMPATIBLE" | "UNKNOWN_IMPLEMENTATION" | "NOT_BUILT" | "NOT_DECLARED" | "SELFTEST_FAILED" | "SOURCE_UNVERIFIED" | "NOT_MEASURED" | "CANCELLED" | "RECOVERY_REQUIRED" | "HTTP_ERROR" | "CONTROL_API_ERROR" | "RESULT_INCOMPLETE" | "INVALID_STATE_TRANSITION" | "RUN_ALREADY_ACTIVE" | "SIGNATURE_INVALID" | "PACKET_SYNTAX_INVALID" | "INTERNAL_ERROR" | "DB_UNAVAILABLE" | "DATASET_IN_USE" | "DATASET_DELETED" | "EXPERIMENT_NOT_FOUND" | "EMPTY_SELECTION" | "INVALID_EXPERIMENT_SELECTION" | "EXPERIMENT_LIMIT_EXCEEDED" | "PREVIEW_STALE" | "IDEMPOTENCY_CONFLICT";
  "field": string | null;
  "message": string;
};

export type ExperimentCasePage = {
  "items": Array<ExperimentCaseView>;
  "page": number;
  "page_size": number;
  "total": number;
};

export type ExperimentCaseView = {
  "case_id": Uuid;
  "counts": Counts | null;
  "dataset": DatasetSummary;
  "key_establishment": KeyEstablishmentOption;
  "materialization_error": Error | null;
  "ordinal": number;
  "phase": "PLANNED" | "MATERIALIZED" | "READY" | "CANCELLED" | "BLOCKED";
  "planned_run_id": Uuid;
  "run_materialized": boolean;
  "run_state": RunState | null;
  "scenario": string;
  "signature": SignatureOption;
};

export type ExperimentCreateRequest = {
  "client_request_id": Uuid;
  "control_contract_version": ControlContractVersion;
  "dataset_ids": Array<Uuid>;
  "key_establishment_ids": Array<AlgorithmId>;
  "preview_hash": Sha256;
  "scenarios": Array<"normal" | "first-amount-plus-one">;
  "signatures": Array<AlgorithmSelection>;
};

export type ExperimentGroupSummary = {
  "active_count": number;
  "cancel_requested_at": Timestamp | null;
  "cancelled_count": number;
  "case_count": number;
  "completed_count": number;
  "control_contract_version": "1.1.0";
  "created_at": Timestamp;
  "experiment_id": Uuid;
  "failed_count": number;
  "pending_count": number;
  "planned_item_executions": number;
  "recovery_required_count": number;
  "rejected_run_count": number;
  "selection_snapshot": ExperimentSelection;
  "status": "QUEUED" | "RUNNING" | "CANCELLING" | "CANCELLED" | "RECOVERY_REQUIRED" | "FAILED" | "PARTIAL_FAILED" | "PARTIAL_CANCELLED" | "COMPLETED_WITH_REJECTIONS" | "COMPLETED";
};

export type ExperimentOptions = {
  "catalog_revision": Sha256;
  "control_contract_version": "1.1.0";
  "fixed_policy": FixedRunPolicy;
  "key_establishments": Array<KeyEstablishmentOption>;
  "limits": ExperimentOptionsLimitsInline;
  "scenarios": Array<ExperimentOptionsScenariosItemsInline>;
  "signatures": Array<SignatureOption>;
};

export type ExperimentPage = {
  "items": Array<ExperimentGroupSummary>;
  "page": number;
  "page_size": number;
  "total": number;
};

export type ExperimentPreview = {
  "can_execute": boolean;
  "case_count": number;
  "cases": Array<ExperimentPreviewCase>;
  "catalog_revision": Sha256;
  "control_contract_version": "1.1.0";
  "fixed_policy": FixedRunPolicy;
  "invalid_selections": Array<Error>;
  "normalized_selection": ExperimentSelection;
  "planned_item_executions": number;
  "preview_hash": Sha256 | null;
};

export type ExperimentPreviewCase = {
  "combination_hash": Sha256;
  "dataset": DatasetSummary;
  "key_establishment": KeyEstablishmentOption;
  "ordinal": number;
  "scenario": string;
  "signature": SignatureOption;
};

export type ExperimentPreviewRequest = {
  "control_contract_version": ControlContractVersion;
  "dataset_ids": Array<Uuid>;
  "key_establishment_ids": Array<AlgorithmId>;
  "scenarios": Array<"normal" | "first-amount-plus-one">;
  "signatures": Array<AlgorithmSelection>;
};

export type ExperimentResultEntry = {
  "case_id": Uuid;
  "counts": Counts | null;
  "dataset": DatasetSummary;
  "key_establishment": KeyEstablishmentOption;
  "materialization_error": Error | null;
  "observations_reason_code": ReasonCode;
  "observed_groups": Array<ActualGroup> | null;
  "ordinal": number;
  "phase": "PLANNED" | "MATERIALIZED" | "READY" | "CANCELLED" | "BLOCKED";
  "planned_run_id": Uuid;
  "result": RunResult | null;
  "result_reason_code": ReasonCode;
  "run_materialized": boolean;
  "run_state": RunState | null;
  "scenario": string;
  "signature": SignatureOption;
};

export type ExperimentResultPage = {
  "items": Array<ExperimentResultEntry>;
  "page": number;
  "page_size": number;
  "total": number;
};

export type ExperimentSelection = {
  "control_contract_version": ControlContractVersion;
  "dataset_ids": Array<Uuid>;
  "key_establishment_ids": Array<AlgorithmId>;
  "scenarios": Array<"normal" | "first-amount-plus-one">;
  "signatures": Array<AlgorithmSelection>;
};

export type FixedRunPolicy = {
  "concurrency": 1;
  "connect_timeout_s": 10;
  "connection_policy": "fresh_per_packet";
  "packet_size": 100;
  "packet_timeout_s": 120;
  "run_timeout_s": 600;
  "threads": 1;
  "timing_policy": "batch-monotonic-v1";
};

export type GatewayContext = {
  "actual_group": ActualGroup;
  "cipher": "TLS_AES_128_GCM_SHA256";
  "connection_id": EntityId;
  "connection_requests": 1;
  "early_data": false;
  "gateway_auth_ref": ControlledRef;
  "nginx_request_id": string;
  "request_id": Uuid;
  "session_reused": false;
  "tls_profile_id": AlgorithmId;
  "tls_version": "TLSv1.3";
};

export type ItemResult = {
  "duplicate": boolean;
  "payload_digest": Sha256 | null;
  "payment_id": EntityId;
  "reason_code": ReasonCode;
  "state": ItemState;
  "valid": boolean | null;
};

export type KeyEstablishmentOption = {
  "available": boolean;
  "classical_component": string;
  "expected_group": string;
  "kem": KeyEstablishmentOptionKemAnyOf0Inline | null;
  "key_establishment_id": AlgorithmId;
  "label": string;
  "reason_code": ReasonCode;
  "security_classification": SecurityClassification;
  "tls_profile": TlsProfile | null;
  "tls_profile_id": AlgorithmId;
};

export type ManagedDatasetCreateRequest = {
  "client_request_id": Uuid;
  "control_contract_version": "1.1.0";
  "counts": Array<1 | 100 | 1000>;
  "name_prefix"?: string;
};

export type ManagedDatasetCreateResult = {
  "control_contract_version": "1.1.0";
  "datasets": Array<DatasetSummary>;
};

export type NativeEvent = {
  "event_type": "STARTED" | "ITEM_PROCESSED" | "RESULT_WRITTEN" | "ERROR";
  "item_index": number | null;
  "reason_code": ReasonCode;
  "schema_version": SchemaVersion;
  "seq": number;
  "task_id": Uuid;
};

export type PacketResult = {
  "accepted_count": Count;
  "duplicate_count": Count;
  "items": Array<ItemResult>;
  "packet_id": Uuid;
  "rejected_count": Count;
  "request_id": Uuid;
  "run_id": Uuid;
  "schema_version": SchemaVersion;
};

export type Payment = {
  "amount_fen": AmountFen;
  "currency": "CNY";
  "payee_id": EntityId;
  "payer_id": EntityId;
  "payment_id": EntityId;
  "purpose": Purpose;
};

export type PaymentPacket = {
  "packet_id": Uuid;
  "records": Array<PaymentPacketRecordsItemsInline>;
  "request_id": Uuid;
  "run_id": Uuid;
};

export type RunConfig = {
  "algorithm": AlgorithmSelection;
  "concurrency": 1;
  "connect_timeout_s": 10;
  "connection_policy": "fresh_per_packet";
  "dataset_digest": Sha256;
  "dataset_id": Uuid;
  "generator_version": string;
  "packet_size": number;
  "packet_timeout_s": 120;
  "run_id": Uuid;
  "run_timeout_s": 600;
  "schema_version": SchemaVersion;
  "threads": 1;
  "timing_policy": "batch-monotonic-v1";
  "tls_profile": TlsProfile;
  "tls_profile_id": AlgorithmId;
};

export type RunContext = {
  "algorithm_id": AlgorithmId;
  "allowed_records": Array<RunContextAllowedRecordsItemsInline>;
  "dataset_digest": Sha256;
  "dataset_id": Uuid;
  "key_id": EntityId;
  "parameter_set_id": AlgorithmId;
  "payer_id": EntityId;
  "public_key_digest": Sha256;
  "public_key_format": string;
  "public_key_ref": ControlledRef;
  "run_id": Uuid;
  "schema_version": SchemaVersion;
  "session_auth_ref": ControlledRef;
  "tls_profile_id": AlgorithmId;
};

export type RunEvent = {
  "elapsed_ms": number | null;
  "event_type": EventType;
  "item_result": ItemResult | null;
  "occurred_at": Timestamp;
  "packet_id": Uuid | null;
  "payment_id": EntityId | null;
  "reason_code": ReasonCode;
  "run_id": Uuid;
  "schema_version": SchemaVersion;
  "seq": number;
  "state": RunState | null;
};

export type RunResult = {
  "acceptance_curve": Array<RunResultAcceptanceCurveItemsInline>;
  "accepted_throughput": number | null;
  "attempts": Array<Attempt>;
  "build_ids": Array<ControlledRef>;
  "combined_change": boolean;
  "config": RunConfig;
  "counts": Counts;
  "environment_digest": Sha256;
  "error": Error | null;
  "items": Array<ItemResult>;
  "mode": DisplayMode;
  "run_id": Uuid;
  "schema_version": SchemaVersion;
  "state": RunState;
  "throughput_reason_code": ReasonCode;
  "timings": Timings;
};

export type SecurityClassification = {
  "classification_id": string;
  "label": string;
  "scheme": "nist_category" | "classical_bits" | "vendor_claim" | "unknown" | "not_applicable";
  "source_ref": ControlledRef | null;
  "value": number | string | null;
};

export type SignatureOption = {
  "capability": EffectiveCapabilities;
  "manifest": AlgorithmManifest;
  "security_classification": SecurityClassification;
  "selection": AlgorithmSelection;
};

export type TimingReasons = {
  "batch_elapsed_ms": ReasonCode;
  "native_wall_ms": ReasonCode;
  "sign_compute_ns": ReasonCode;
  "tls_phase_observed_ms": ReasonCode;
  "verify_compute_ns": ReasonCode;
};

export type Timings = {
  "batch_elapsed_ms": ObservedMs;
  "native_wall_ms": ObservedMs;
  "reason_codes": TimingReasons;
  "sign_compute_ns": ComputeNs;
  "tls_phase_observed_ms": ObservedMs;
  "verify_compute_ns": ComputeNs;
};

export type TlsProfile = {
  "ca_ref": ControlledRef;
  "cipher_policy": "TLS_AES_128_GCM_SHA256";
  "connection_policy": "fresh_per_packet";
  "early_data": false;
  "endpoint_ref": ControlledRef;
  "expected_cert_public_key_type": "ECDSA P-256";
  "expected_group": ActualGroup;
  "http_version": "1.1";
  "id": "tls-classical-v1" | "tls-hybrid-v1";
  "schema_version": SchemaVersion;
  "server_name": "localhost";
  "session_resumption": false;
  "source_build_evidence": TlsProfileSourceBuildEvidenceInline;
  "tls_version": "1.3";
  "verify_hostname": true;
  "verify_peer": true;
};

export type VerificationItem = {
  "payload_digest": Sha256;
  "payment_id": EntityId;
  "reason_code": ReasonCode;
  "valid": boolean;
};

export type VerificationResult = {
  "items": Array<VerificationItem>;
  "packet_id": Uuid;
  "rejected_count": Count;
  "request_id": Uuid;
  "run_id": Uuid;
  "schema_version": SchemaVersion;
  "verified_count": Count;
};

export type VerifiedInstruction = {
  "algorithm_id": AlgorithmId;
  "dataset_digest": Sha256;
  "dataset_id": Uuid;
  "key_id": EntityId;
  "parameter_set_id": AlgorithmId;
  "payload_digest": Sha256;
  "payment": Payment;
  "run_id": Uuid;
  "tls_profile_id": AlgorithmId;
};

export type VerifiedPacket = {
  "gateway_context": GatewayContext;
  "instructions": Array<VerifiedInstruction>;
  "packet_id": Uuid;
  "rejections": Array<VerifiedPacketRejectionsItemsInline>;
  "request_id": Uuid;
  "run_id": Uuid;
};

export type ActualGroup = "X25519" | "X25519MLKEM768";

export type AlgorithmId = string;

export type AlgorithmKind = "signature" | "kem";

export type AmountFen = number;

export type AttemptState = "SENT" | "CONFIRMED" | "TRANSPORT_FAILED" | "UNKNOWN";

export type Backend = "openssl" | "liboqs" | "external_executable";

export type ComputeNs = number | null;

export type ControlContractVersion = "1.1.0";

export type ControlledRef = string;

export type Count = number;

export type DatasetState = "DRAFT" | "FROZEN";

export type DisplayMode = "realtime" | "history";

export type EntityId = string;

export type EventType = "STATE_CHANGED" | "PACKET_SENT" | "ITEM_RESULT" | "ATTEMPT_RESULT" | "CANCEL_REQUESTED" | "RECOVERY_REQUIRED" | "FINAL_RESULT" | "ERROR";

export type Implementation = "ref" | "avx2" | "auto" | "unknown";

export type ItemState = "PENDING" | "ACCEPTED" | "REJECTED" | "NOT_SENT" | "UNKNOWN";

export type ObservedMs = number | null;

export type Operation = "keygen" | "sign_batch" | "verify_batch" | "kem_roundtrip" | "benchmark";

export type PayloadB64 = string;

export type Purpose = string;

export type ReasonCode = "INVALID_JSON" | "DUPLICATE_JSON_KEY" | "SCHEMA_INVALID" | "UNKNOWN_FIELD" | "INVALID_ENCODING" | "INVALID_BASE64" | "INVALID_ID" | "INVALID_AMOUNT" | "INVALID_PURPOSE" | "LIMIT_EXCEEDED" | "TRAILING_BYTES" | "KEY_REF_INVALID" | "DATASET_NOT_FROZEN" | "DATASET_CONFLICT" | "CONTENT_CONFLICT" | "RUN_CONTEXT_MISMATCH" | "RUN_NOT_FOUND" | "UNAUTHORIZED" | "PROFILE_MISMATCH" | "PROFILE_UNVERIFIED" | "TLS_CERTIFICATE_ERROR" | "TLS_HANDSHAKE_FAILED" | "TLS_TRANSPORT_ERROR" | "NATIVE_INPUT_INVALID" | "NATIVE_UNAVAILABLE" | "NATIVE_FAILURE" | "NATIVE_TIMEOUT" | "IMPLEMENTATION_UNAVAILABLE" | "IMPLEMENTATION_UNVERIFIED" | "CPU_INCOMPATIBLE" | "UNKNOWN_IMPLEMENTATION" | "NOT_BUILT" | "NOT_DECLARED" | "SELFTEST_FAILED" | "SOURCE_UNVERIFIED" | "NOT_MEASURED" | "CANCELLED" | "RECOVERY_REQUIRED" | "HTTP_ERROR" | "CONTROL_API_ERROR" | "RESULT_INCOMPLETE" | "INVALID_STATE_TRANSITION" | "RUN_ALREADY_ACTIVE" | "SIGNATURE_INVALID" | "PACKET_SYNTAX_INVALID" | "INTERNAL_ERROR" | "DB_UNAVAILABLE" | "DATASET_IN_USE" | "DATASET_DELETED" | "EXPERIMENT_NOT_FOUND" | "EMPTY_SELECTION" | "INVALID_EXPERIMENT_SELECTION" | "EXPERIMENT_LIMIT_EXCEEDED" | "PREVIEW_STALE" | "IDEMPOTENCY_CONFLICT" | null;

export type RunState = "QUEUED" | "PREFLIGHT" | "PREPARING" | "RUNNING" | "FINALIZING" | "COMPLETED" | "COMPLETED_WITH_REJECTIONS" | "FAILED" | "CANCELLED" | "RECOVERY_REQUIRED";

export type SchemaVersion = "1.0.0";

export type Sha256 = string;

export type SignatureB64 = string;

export type SignatureLengthMode = "fixed" | "variable";

export type Timestamp = string;

export type Uuid = string;
