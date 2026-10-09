# Generated from contracts/v1/schema.json; sha256: 6d46909302fa66d259aa51f8ae944f9e8752bdec4e7232a2f9bf263edc37258e

# Regenerate with tools/contracts/generate_types.py.

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypeAlias, TypedDict

schema_source_sha256 = '6d46909302fa66d259aa51f8ae944f9e8752bdec4e7232a2f9bf263edc37258e'



class AlgorithmManifestKeyFormatInline(TypedDict):
    ciphertext: str | None
    private_key: str | None
    public_key: str | None
    signature: str | None

class AlgorithmManifestLengthBoundsInline(TypedDict):
    ciphertext_max_bytes: int | None
    private_key_max_bytes: int | None
    public_key_max_bytes: int | None
    signature_max_bytes: int | None

class AlgorithmManifestSecurityClaimAnyOf1Inline(TypedDict):
    claim: str
    source_ref: ControlledRef

class PaymentPacketRecordsItemsInline(TypedDict):
    payload_b64: PayloadB64
    payment_id: EntityId
    signature_b64: SignatureB64

class RunContextAllowedRecordsItemsInline(TypedDict):
    payment_id: EntityId
    record_digest: Sha256

class RunResultAcceptanceCurveItemsInline(TypedDict):
    elapsed_ms: float
    unique_accepted: Count

class TlsProfileSourceBuildEvidenceArtifactSha256Inline(TypedDict):
    curl: Sha256
    nginx: Sha256
    openssl: Sha256

class TlsProfileSourceBuildEvidenceInline(TypedDict):
    artifact_sha256: TlsProfileSourceBuildEvidenceArtifactSha256Inline
    build_id: ControlledRef
    evidence_ref: ControlledRef
    evidence_sha256: Sha256
    source_commits: TlsProfileSourceBuildEvidenceSourceCommitsInline

class TlsProfileSourceBuildEvidenceSourceCommitsInline(TypedDict):
    curl: str
    liboqs: str
    nginx: str
    openssl: str
    oqs_provider: str

class VerifiedPacketRejectionsItemsInline(TypedDict):
    payment_id: EntityId
    reason_code: ReasonCode

class AcceptanceResult(TypedDict):
    item: ItemResult
    run_id: Uuid
    schema_version: SchemaVersion

class AlgorithmManifest(TypedDict):
    algorithm_id: AlgorithmId
    backend: Backend
    entrypoint_id: ControlledRef
    implementation_id: AlgorithmId
    key_format: AlgorithmManifestKeyFormatInline
    kind: AlgorithmKind
    length_bounds: AlgorithmManifestLengthBoundsInline
    length_reason_code: ReasonCode
    license: str
    operations: list[Operation]
    parameter_set_id: AlgorithmId
    registration_id: str
    required_cpu_features: list[str]
    schema_version: SchemaVersion
    security_claim: None | AlgorithmManifestSecurityClaimAnyOf1Inline
    signature_length_mode: SignatureLengthMode | None
    source_commit: str
    upstream: str

class AlgorithmSelection(TypedDict):
    algorithm_id: AlgorithmId
    implementation_id: AlgorithmId
    parameter_set_id: AlgorithmId

class Attempt(TypedDict):
    attempt_id: Uuid
    duplicate: bool
    ended_at: Timestamp | None
    http_status: int | None
    packet_id: Uuid
    payment_ids: list[EntityId]
    reason_code: ReasonCode
    request_id: Uuid
    run_id: Uuid
    started_at: Timestamp
    state: AttemptState

class ComputeTimingReasons(TypedDict):
    sign_compute_ns: ReasonCode
    verify_compute_ns: ReasonCode

class Counts(TypedDict):
    accepted: Count
    duplicate_attempts: int
    not_sent: Count
    pending: Count
    rejected: Count
    total: Count
    unknown: Count

class CryptoKeyRefs(TypedDict):
    private_key_ref: ControlledRef
    public_key_ref: ControlledRef

class CryptoResult(TypedDict):
    algorithm_id: AlgorithmId
    error: Error | None
    exit_code: Literal[0, 2, 3, 4]
    implementation_id: AlgorithmId
    items: list[CryptoResultItem]
    key_refs: CryptoKeyRefs | None
    native_wall_ms: ObservedMs
    native_wall_reason_code: ReasonCode
    operation: Operation
    parameter_set_id: AlgorithmId
    schema_version: SchemaVersion
    shared_secret_length: int | None
    shared_secret_match: bool | None
    status: Literal['PROCESSED', 'ERROR']
    task_id: Uuid

class CryptoResultItem(TypedDict):
    buffer_capacity: int | None
    message_ref: ControlledRef | None
    reason_code: ReasonCode
    sign_compute_ns: ComputeNs
    signature_actual_length: int | None
    signature_ref: ControlledRef | None
    timing_reasons: ComputeTimingReasons
    valid: bool | None
    verify_compute_ns: ComputeNs

class CryptoTask(TypedDict):
    algorithm_id: AlgorithmId
    ciphertext_ref: ControlledRef | None
    implementation_id: AlgorithmId
    iterations: int | None
    key_ref: ControlledRef | None
    message_refs: list[ControlledRef]
    operation: Operation
    output_refs: list[ControlledRef]
    parameter_set_id: AlgorithmId
    schema_version: SchemaVersion
    signature_refs: list[ControlledRef]
    task_id: Uuid

class Dataset(TypedDict):
    created_at: Timestamp
    currency: Literal['CNY']
    dataset_digest: Sha256 | None
    dataset_id: Uuid
    generator_version: str
    items: list[Payment]
    schema_version: SchemaVersion
    seed: int
    state: DatasetState

class EffectiveCapabilities(TypedDict):
    actual_implementation: Implementation
    algorithm_id: AlgorithmId
    available: bool
    binary_sha256: Sha256 | None
    build_id: ControlledRef | None
    built: bool
    declared: bool
    implementation_evidence: ControlledRef | None
    implementation_id: AlgorithmId
    parameter_set_id: AlgorithmId
    reason_code: ReasonCode
    requested_implementation: Implementation
    runtime_compatible: bool
    schema_version: SchemaVersion
    selftest_passed: bool

class Error(TypedDict):
    error_code: Literal['INVALID_JSON', 'DUPLICATE_JSON_KEY', 'SCHEMA_INVALID', 'UNKNOWN_FIELD', 'INVALID_ENCODING', 'INVALID_BASE64', 'INVALID_ID', 'INVALID_AMOUNT', 'INVALID_PURPOSE', 'LIMIT_EXCEEDED', 'TRAILING_BYTES', 'KEY_REF_INVALID', 'DATASET_NOT_FROZEN', 'DATASET_CONFLICT', 'CONTENT_CONFLICT', 'RUN_CONTEXT_MISMATCH', 'RUN_NOT_FOUND', 'UNAUTHORIZED', 'PROFILE_MISMATCH', 'PROFILE_UNVERIFIED', 'TLS_CERTIFICATE_ERROR', 'TLS_HANDSHAKE_FAILED', 'TLS_TRANSPORT_ERROR', 'NATIVE_INPUT_INVALID', 'NATIVE_UNAVAILABLE', 'NATIVE_FAILURE', 'NATIVE_TIMEOUT', 'IMPLEMENTATION_UNAVAILABLE', 'IMPLEMENTATION_UNVERIFIED', 'CPU_INCOMPATIBLE', 'UNKNOWN_IMPLEMENTATION', 'NOT_BUILT', 'NOT_DECLARED', 'SELFTEST_FAILED', 'SOURCE_UNVERIFIED', 'NOT_MEASURED', 'CANCELLED', 'RECOVERY_REQUIRED', 'HTTP_ERROR', 'CONTROL_API_ERROR', 'RESULT_INCOMPLETE', 'INVALID_STATE_TRANSITION', 'RUN_ALREADY_ACTIVE', 'SIGNATURE_INVALID', 'PACKET_SYNTAX_INVALID', 'INTERNAL_ERROR', 'DB_UNAVAILABLE']
    field: str | None
    message: str

class GatewayContext(TypedDict):
    actual_group: ActualGroup
    cipher: Literal['TLS_AES_128_GCM_SHA256']
    connection_id: EntityId
    connection_requests: Literal[1]
    early_data: Literal[False]
    gateway_auth_ref: ControlledRef
    nginx_request_id: str
    request_id: Uuid
    session_reused: Literal[False]
    tls_profile_id: AlgorithmId
    tls_version: Literal['TLSv1.3']

class ItemResult(TypedDict):
    duplicate: bool
    payload_digest: Sha256 | None
    payment_id: EntityId
    reason_code: ReasonCode
    state: ItemState
    valid: bool | None

class NativeEvent(TypedDict):
    event_type: Literal['STARTED', 'ITEM_PROCESSED', 'RESULT_WRITTEN', 'ERROR']
    item_index: int | None
    reason_code: ReasonCode
    schema_version: SchemaVersion
    seq: int
    task_id: Uuid

class PacketResult(TypedDict):
    accepted_count: Count
    duplicate_count: Count
    items: list[ItemResult]
    packet_id: Uuid
    rejected_count: Count
    request_id: Uuid
    run_id: Uuid
    schema_version: SchemaVersion

class Payment(TypedDict):
    amount_fen: AmountFen
    currency: Literal['CNY']
    payee_id: EntityId
    payer_id: EntityId
    payment_id: EntityId
    purpose: Purpose

class PaymentPacket(TypedDict):
    packet_id: Uuid
    records: list[PaymentPacketRecordsItemsInline]
    request_id: Uuid
    run_id: Uuid

class RunConfig(TypedDict):
    algorithm: AlgorithmSelection
    concurrency: Literal[1]
    connect_timeout_s: Literal[10]
    connection_policy: Literal['fresh_per_packet']
    dataset_digest: Sha256
    dataset_id: Uuid
    generator_version: str
    packet_size: int
    packet_timeout_s: Literal[120]
    run_id: Uuid
    run_timeout_s: Literal[600]
    schema_version: SchemaVersion
    threads: Literal[1]
    timing_policy: Literal['batch-monotonic-v1']
    tls_profile: TlsProfile
    tls_profile_id: AlgorithmId

class RunContext(TypedDict):
    algorithm_id: AlgorithmId
    allowed_records: list[RunContextAllowedRecordsItemsInline]
    dataset_digest: Sha256
    dataset_id: Uuid
    key_id: EntityId
    parameter_set_id: AlgorithmId
    payer_id: EntityId
    public_key_digest: Sha256
    public_key_format: str
    public_key_ref: ControlledRef
    run_id: Uuid
    schema_version: SchemaVersion
    session_auth_ref: ControlledRef
    tls_profile_id: AlgorithmId

class RunEvent(TypedDict):
    elapsed_ms: float | None
    event_type: EventType
    item_result: ItemResult | None
    occurred_at: Timestamp
    packet_id: Uuid | None
    payment_id: EntityId | None
    reason_code: ReasonCode
    run_id: Uuid
    schema_version: SchemaVersion
    seq: int
    state: RunState | None

class RunResult(TypedDict):
    acceptance_curve: list[RunResultAcceptanceCurveItemsInline]
    accepted_throughput: float | None
    attempts: list[Attempt]
    build_ids: list[ControlledRef]
    combined_change: bool
    config: RunConfig
    counts: Counts
    environment_digest: Sha256
    error: Error | None
    items: list[ItemResult]
    mode: DisplayMode
    run_id: Uuid
    schema_version: SchemaVersion
    state: RunState
    throughput_reason_code: ReasonCode
    timings: Timings

class TimingReasons(TypedDict):
    batch_elapsed_ms: ReasonCode
    native_wall_ms: ReasonCode
    sign_compute_ns: ReasonCode
    tls_phase_observed_ms: ReasonCode
    verify_compute_ns: ReasonCode

class Timings(TypedDict):
    batch_elapsed_ms: ObservedMs
    native_wall_ms: ObservedMs
    reason_codes: TimingReasons
    sign_compute_ns: ComputeNs
    tls_phase_observed_ms: ObservedMs
    verify_compute_ns: ComputeNs

class TlsProfile(TypedDict):
    ca_ref: ControlledRef
    cipher_policy: Literal['TLS_AES_128_GCM_SHA256']
    connection_policy: Literal['fresh_per_packet']
    early_data: Literal[False]
    endpoint_ref: ControlledRef
    expected_cert_public_key_type: Literal['ECDSA P-256']
    expected_group: ActualGroup
    http_version: Literal['1.1']
    id: Literal['tls-classical-v1', 'tls-hybrid-v1']
    schema_version: SchemaVersion
    server_name: Literal['localhost']
    session_resumption: Literal[False]
    source_build_evidence: TlsProfileSourceBuildEvidenceInline
    tls_version: Literal['1.3']
    verify_hostname: Literal[True]
    verify_peer: Literal[True]

class VerificationItem(TypedDict):
    payload_digest: Sha256
    payment_id: EntityId
    reason_code: ReasonCode
    valid: bool

class VerificationResult(TypedDict):
    items: list[VerificationItem]
    packet_id: Uuid
    rejected_count: Count
    request_id: Uuid
    run_id: Uuid
    schema_version: SchemaVersion
    verified_count: Count

class VerifiedInstruction(TypedDict):
    algorithm_id: AlgorithmId
    dataset_digest: Sha256
    dataset_id: Uuid
    key_id: EntityId
    parameter_set_id: AlgorithmId
    payload_digest: Sha256
    payment: Payment
    run_id: Uuid
    tls_profile_id: AlgorithmId

class VerifiedPacket(TypedDict):
    gateway_context: GatewayContext
    instructions: list[VerifiedInstruction]
    packet_id: Uuid
    rejections: list[VerifiedPacketRejectionsItemsInline]
    request_id: Uuid
    run_id: Uuid

ActualGroup: TypeAlias = Literal['X25519', 'X25519MLKEM768']

AlgorithmId: TypeAlias = str

AlgorithmKind: TypeAlias = Literal['signature', 'kem']

AmountFen: TypeAlias = int

AttemptState: TypeAlias = Literal['SENT', 'CONFIRMED', 'TRANSPORT_FAILED', 'UNKNOWN']

Backend: TypeAlias = Literal['openssl', 'liboqs', 'external_executable']

ComputeNs: TypeAlias = int | None

ControlledRef: TypeAlias = str

Count: TypeAlias = int

DatasetState: TypeAlias = Literal['DRAFT', 'FROZEN']

DisplayMode: TypeAlias = Literal['realtime', 'history']

EntityId: TypeAlias = str

EventType: TypeAlias = Literal['STATE_CHANGED', 'PACKET_SENT', 'ITEM_RESULT', 'ATTEMPT_RESULT', 'CANCEL_REQUESTED', 'RECOVERY_REQUIRED', 'FINAL_RESULT', 'ERROR']

Implementation: TypeAlias = Literal['ref', 'avx2', 'auto', 'unknown']

ItemState: TypeAlias = Literal['PENDING', 'ACCEPTED', 'REJECTED', 'NOT_SENT', 'UNKNOWN']

ObservedMs: TypeAlias = float | None

Operation: TypeAlias = Literal['keygen', 'sign_batch', 'verify_batch', 'kem_roundtrip', 'benchmark']

PayloadB64: TypeAlias = str

Purpose: TypeAlias = str

ReasonCode: TypeAlias = Literal['INVALID_JSON', 'DUPLICATE_JSON_KEY', 'SCHEMA_INVALID', 'UNKNOWN_FIELD', 'INVALID_ENCODING', 'INVALID_BASE64', 'INVALID_ID', 'INVALID_AMOUNT', 'INVALID_PURPOSE', 'LIMIT_EXCEEDED', 'TRAILING_BYTES', 'KEY_REF_INVALID', 'DATASET_NOT_FROZEN', 'DATASET_CONFLICT', 'CONTENT_CONFLICT', 'RUN_CONTEXT_MISMATCH', 'RUN_NOT_FOUND', 'UNAUTHORIZED', 'PROFILE_MISMATCH', 'PROFILE_UNVERIFIED', 'TLS_CERTIFICATE_ERROR', 'TLS_HANDSHAKE_FAILED', 'TLS_TRANSPORT_ERROR', 'NATIVE_INPUT_INVALID', 'NATIVE_UNAVAILABLE', 'NATIVE_FAILURE', 'NATIVE_TIMEOUT', 'IMPLEMENTATION_UNAVAILABLE', 'IMPLEMENTATION_UNVERIFIED', 'CPU_INCOMPATIBLE', 'UNKNOWN_IMPLEMENTATION', 'NOT_BUILT', 'NOT_DECLARED', 'SELFTEST_FAILED', 'SOURCE_UNVERIFIED', 'NOT_MEASURED', 'CANCELLED', 'RECOVERY_REQUIRED', 'HTTP_ERROR', 'CONTROL_API_ERROR', 'RESULT_INCOMPLETE', 'INVALID_STATE_TRANSITION', 'RUN_ALREADY_ACTIVE', 'SIGNATURE_INVALID', 'PACKET_SYNTAX_INVALID', 'INTERNAL_ERROR', 'DB_UNAVAILABLE'] | None

RunState: TypeAlias = Literal['QUEUED', 'PREFLIGHT', 'PREPARING', 'RUNNING', 'FINALIZING', 'COMPLETED', 'COMPLETED_WITH_REJECTIONS', 'FAILED', 'CANCELLED', 'RECOVERY_REQUIRED']

SchemaVersion: TypeAlias = Literal['1.0.0']

Sha256: TypeAlias = str

SignatureB64: TypeAlias = str

SignatureLengthMode: TypeAlias = Literal['fixed', 'variable']

Timestamp: TypeAlias = str

Uuid: TypeAlias = str
