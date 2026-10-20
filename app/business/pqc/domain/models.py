"""P06 model ABI, owned by the main Agent; managed by the existing Tortoise app."""

from __future__ import annotations

from uuid import UUID, uuid4

from tortoise import fields

from app.utils import AuditMixin, BaseModel

# Tortoise consumes each concrete Meta independently; inheriting BaseModel.Meta
# would also inherit abstract=True. Keep concrete metadata and suppress only
# the static nested-class override diagnostic, as in the framework models.


class Dataset(BaseModel, AuditMixin):
    dataset_id = fields.UUIDField(primary_key=True, default=uuid4, description="Immutable dataset namespace")
    owner_id = fields.CharField(max_length=64, description="Authenticated control owner")
    state = fields.CharField(max_length=16, default="DRAFT", description="DRAFT or FROZEN only")
    generator_version = fields.CharField(max_length=64, description="Deterministic business generator")
    seed = fields.BigIntField(description="uint32 business seed, never cryptographic randomness")
    currency = fields.CharField(max_length=3, default="CNY", description="Integer fen currency")
    dataset_digest = fields.CharField(max_length=64, null=True, description="SHA256 of exact B05 dataset bytes")
    frozen_bytes = fields.BinaryField(null=True, description="Exact immutable B05 content snapshot")
    display_name = fields.CharField(max_length=128, null=True, description="Management name, excluded from signed B05 bytes")
    deleted_at = fields.DatetimeField(null=True, description="Removed from new selections, history retained")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_dataset"


class PaymentItem(BaseModel):
    dataset_id: UUID
    dataset = fields.ForeignKeyField("app_system.Dataset", related_name="payment_items", on_delete=fields.RESTRICT, description="Dataset content owner")
    payment_id = fields.CharField(max_length=64, description="Unique inside the dataset, reusable in other Runs")
    payer_id = fields.CharField(max_length=64, description="Synthetic payer")
    payee_id = fields.CharField(max_length=64, description="Synthetic recipient")
    amount_fen = fields.BigIntField(description="Strict integer fen 1..10^12")
    currency = fields.CharField(max_length=3, description="CNY")
    purpose = fields.CharField(max_length=256, description="NFC UTF-8 <=256 bytes, service enforces byte bound")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_payment_item"
        unique_together = (("dataset", "payment_id"),)


class RunMetadata(BaseModel, AuditMixin):
    run_id = fields.UUIDField(primary_key=True, default=uuid4, description="Server-generated experiment namespace")
    dataset_id: UUID
    dataset = fields.ForeignKeyField("app_system.Dataset", related_name="runs", on_delete=fields.RESTRICT, description="Shared frozen content, never copied by a Run")
    owner_id = fields.CharField(max_length=64, description="Authenticated experiment owner")
    dataset_digest = fields.CharField(max_length=64, description="Frozen digest bound at initialization")
    state = fields.CharField(max_length=32, default="QUEUED", description="B08 execution state")
    config_snapshot = fields.JSONField(description="Complete immutable P02 RunConfig")
    result_snapshot = fields.JSONField(null=True, description="Final P02 RunResult, P07 worker owns observations")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_run"
        indexes = (("owner_id", "state"),)


class RunContextRecord(BaseModel):
    run_id: UUID
    run = fields.OneToOneField("app_system.RunMetadata", related_name="context_record", on_delete=fields.RESTRICT, description="One internally registered context per Run")
    context_snapshot = fields.JSONField(description="Public metadata and controlled references only, no private material")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_run_context"


class Acceptance(BaseModel):
    run_id: UUID
    run = fields.ForeignKeyField("app_system.RunMetadata", related_name="item_results", on_delete=fields.RESTRICT, description="Run result namespace")
    payment_id = fields.CharField(max_length=64, description="Exactly one canonical result per Run/payment")
    state = fields.CharField(max_length=16, default="PENDING", description="B08 item partition")
    valid = fields.BooleanField(null=True, description="Verification conclusion, null for unconfirmed/unsent")
    reason_code = fields.CharField(max_length=64, null=True, description="Fixed P02 error category")
    payload_digest = fields.CharField(max_length=64, null=True, description="Exact signed payload SHA256, not signature bytes")
    accepted_at = fields.DatetimeField(null=True, description="Time unique instruction was accepted")
    payment_snapshot = fields.JSONField(null=True, description="Immutable accepted synthetic instruction")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_acceptance"
        unique_together = (("run", "payment_id"),)


class AttemptRecord(BaseModel):
    attempt_id = fields.UUIDField(primary_key=True, default=uuid4, description="Separate HTTP Attempt identity")
    run_id: UUID
    run = fields.ForeignKeyField("app_system.RunMetadata", related_name="attempts", on_delete=fields.RESTRICT, description="Run namespace, attempts never add workload items")
    packet_id = fields.UUIDField(description="Packet correlation index")
    request_id = fields.UUIDField(description="Request correlation index")
    state = fields.CharField(max_length=32, description="SENT/CONFIRMED/TRANSPORT_FAILED/UNKNOWN")
    duplicate = fields.BooleanField(default=False, description="Confirmed response contained at least one verified duplicate")
    payment_ids = fields.JSONField(description="1..100 existing Run item identifiers")
    started_at = fields.DatetimeField(description="RFC3339 public observation")
    ended_at = fields.DatetimeField(null=True, description="null until response/uncertainty finalized")
    reason_code = fields.CharField(max_length=64, null=True, description="Fixed P02 uncertainty/failure category")
    http_status = fields.IntField(null=True, description="Original transport status")
    response_snapshot = fields.JSONField(null=True, description="Public response decisions only, no credentials")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_attempt"
        indexes = (("run", "packet_id"), ("run", "request_id"))


class RunEventRecord(BaseModel):
    run_id: UUID
    run = fields.ForeignKeyField("app_system.RunMetadata", related_name="events", on_delete=fields.RESTRICT, description="Append-only Run observations")
    seq = fields.BigIntField(description="Monotonic sequence within Run")
    event_snapshot = fields.JSONField(description="Exact public P02 RunEvent")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_run_event"
        unique_together = (("run", "seq"),)


class DatasetCreationRequest(BaseModel, AuditMixin):
    owner_id = fields.CharField(max_length=64, description="Authenticated batch creator")
    client_request_id = fields.UUIDField(description="Client retry identity")
    request_hash = fields.CharField(max_length=64, description="Canonical request SHA256")
    dataset_ids = fields.JSONField(description="Atomic response identities")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_dataset_request"
        unique_together = (("owner_id", "client_request_id"),)


class ExperimentAdmission(BaseModel):
    control_id = fields.CharField(primary_key=True, max_length=32, description="Singleton serial experiment admission gate")
    accepting = fields.BooleanField(default=True, description="Explicit normal stop closes admission before cancelling Groups")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_experiment_admission"


class ExperimentGroup(BaseModel, AuditMixin):
    experiment_id = fields.UUIDField(primary_key=True, default=uuid4, description="Persistent experiment identity")
    owner_id = fields.CharField(max_length=64, description="Authenticated experiment owner")
    client_request_id = fields.UUIDField(description="Client retry identity")
    request_hash = fields.CharField(max_length=64, description="Canonical selection and preview hash")
    preview_hash = fields.CharField(max_length=64, description="Validated preview digest")
    control_contract_version = fields.CharField(max_length=16, default="1.1.0", description="Control extension version")
    selection_snapshot = fields.JSONField(description="Immutable normalized selection")
    catalog_snapshot = fields.JSONField(description="Public capability and policy snapshot")
    cancel_requested_at = fields.DatetimeField(null=True, description="Durable cancellation intent")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_experiment_group"
        unique_together = (("owner_id", "client_request_id"),)
        indexes = (("owner_id", "created_at"),)


class ExperimentCase(BaseModel):
    case_id = fields.UUIDField(primary_key=True, default=uuid4, description="Immutable combination identity")
    group_id: UUID
    group = fields.ForeignKeyField("app_system.ExperimentGroup", related_name="cases", on_delete=fields.RESTRICT, description="Owning experiment")
    dataset_id: UUID
    dataset = fields.ForeignKeyField("app_system.Dataset", related_name="experiment_cases", on_delete=fields.RESTRICT, description="Shared immutable workload")
    ordinal = fields.IntField(description="Stable one-based B S K F order")
    combination_hash = fields.CharField(max_length=64, description="Unique canonical combination")
    planned_run_id = fields.UUIDField(unique=True, description="Reserved once, unchanged across recovery")
    run_id: UUID | None
    run = fields.OneToOneField("app_system.RunMetadata", related_name="experiment_case", on_delete=fields.RESTRICT, null=True, description="Lazily materialized Run")
    phase = fields.CharField(max_length=16, default="PLANNED", description="PLANNED MATERIALIZED READY CANCELLED BLOCKED")
    run_config_snapshot = fields.JSONField(description="Authoritative public RunConfig")
    execution_metadata_snapshot = fields.JSONField(description="Authoritative public experiment inputs and selected leaves")
    materialization_error = fields.JSONField(null=True, description="Preserved conflict diagnostic")

    class Meta:  # pyright: ignore[reportIncompatibleVariableOverride]
        table = "biz_pqc_experiment_case"
        unique_together = (("group", "ordinal"), ("group", "combination_hash"))
