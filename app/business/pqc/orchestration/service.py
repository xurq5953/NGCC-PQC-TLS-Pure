"""S01–S02: authorize and freeze Run configuration, then prepare real keys."""

from __future__ import annotations

import asyncio
import hashlib
import os
from copy import deepcopy
from uuid import uuid4

from app.business.pqc.bank_transport.service import runner
from app.business.pqc.bank_transport.storage import register_context
from app.business.pqc.business import repository as business
from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain import service as datasets
from native.core.process_control import execution_scope
from native.external.registry import RegistryRunner
from profiles.tls import gateway
from tools.contracts.canonical_encoding import CONTEXT_FIELDS, encode_payload, encode_record
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

from . import repository
from . import runtime_files as files

FAULT = "first-amount-plus-one"


def capabilities() -> dict:
    native = runner()
    keys = ("algorithm_id", "parameter_set_id", "implementation_id")
    values = []
    for manifest in native.manifests:
        cap = next(c for c in native._capabilities if all(c[k] == manifest[k] for k in keys))
        values.append(dict(manifest=deepcopy(manifest), capability=deepcopy(cap)))
    return dict(algorithms=values, tls_profiles=[gateway.resolve_profile(p) for p in ("tls-classical-v1", "tls-hybrid-v1")], demo_mode=os.environ.get("DEMO_MODE") == "true")


def preflight(triple: dict, profile_id: str, *, native=None):
    validate("algorithm_selection", triple)
    native = runner() if native is None else native
    manifest = next((m for m in native.manifests if all(m[k] == v for k, v in triple.items())), None)
    if manifest is None or manifest["kind"] != "signature":
        raise ContractError("UNKNOWN_IMPLEMENTATION", "Payment requires an exact registered signature triple")
    cap = next(c for c in native._capabilities if all(c[k] == v for k, v in triple.items()))
    if not cap["available"]:
        raise ContractError(cap["reason_code"], "Selected signature implementation is unavailable")
    if not {"keygen", "sign_batch", "verify_batch"} <= set(manifest["operations"]):
        raise ContractError("NOT_DECLARED", "Signature registration lacks required operations")
    return deepcopy(manifest), deepcopy(cap), gateway.resolve_profile(profile_id)


def build_run_config(run_id: str, dataset: dict, algorithm: dict, profile: dict, *, packet_size: int = 100) -> dict:
    config = dict(
        schema_version="1.0.0",
        run_id=run_id,
        dataset_id=dataset["dataset_id"],
        dataset_digest=dataset["dataset_digest"],
        generator_version=dataset["generator_version"],
        algorithm=deepcopy(algorithm),
        tls_profile_id=profile["id"],
        tls_profile=profile,
        packet_size=packet_size,
        concurrency=1,
        threads=1,
        connection_policy="fresh_per_packet",
        connect_timeout_s=10,
        packet_timeout_s=120,
        run_timeout_s=600,
        timing_policy="batch-monotonic-v1",
    )
    validate("run_config", config)
    return config


async def create(actor: ControlActor, dataset_id: str, algorithm: dict, tls_profile_id: str, *, packet_size: int = 100, fault_plan: str | None = None) -> dict:
    from app.business.pqc.domain.management import get_summary

    if (await get_summary(actor, dataset_id))["deleted_at"] is not None:
        raise ContractError("DATASET_DELETED", "Batch has been removed from new experiments")
    dataset = await datasets.get_dataset(actor, dataset_id)
    if dataset["state"] != "FROZEN" or not 1 <= len(dataset["items"]) <= 1000:
        raise ContractError("DATASET_NOT_FROZEN", "Run requires a frozen 1..1000-item Dataset")
    if type(packet_size) is not int or not 1 <= packet_size <= 100:
        raise ContractError("LIMIT_EXCEEDED", "Packet size must be 1..100")
    manifest, cap, profile = preflight(algorithm, tls_profile_id)
    if fault_plan is not None and (fault_plan != FAULT or os.environ.get("DEMO_MODE") != "true"):
        raise ContractError("UNAUTHORIZED", "Fixed amount demonstration requires DEMO_MODE")
    if fault_plan and dataset["items"][0]["amount_fen"] >= 10**12:
        raise ContractError("LIMIT_EXCEEDED", "Demonstration amount exceeds the canonical bound")
    run_id = str(uuid4())
    config = build_run_config(run_id, dataset, algorithm, profile, packet_size=packet_size)
    root = files.run_directory(run_id, create=True)
    files.write_once(root / "config.json", files.json_bytes(config))
    files.write_once(
        root / "experiment.json",
        files.json_bytes(
            dict(
                run_id=run_id,
                fault_plan=fault_plan,
                fault_description=None if fault_plan is None else "After real signing, add one fen to the first payload amount; original signature and frozen Dataset remain unchanged",
                manifest=manifest,
                capability=cap,
                process_policy="one sign_batch, sequential packets, fresh curl per packet",
            )
        ),
    )
    return await business.create_run(actor, config)


async def prepare(run_id: str, *, cancellation_check=None, process_observer=None) -> dict:
    snapshot = await repository.snapshot(run_id)
    config = snapshot["config"]

    def initialize_native():
        with execution_scope(cancellation_check=cancellation_check, process_observer=process_observer):
            native = RegistryRunner()
            manifest, cap, profile = preflight(config["algorithm"], config["tls_profile_id"], native=native)
            return native, manifest, cap, profile

    native, manifest, cap, profile = await asyncio.to_thread(initialize_native)
    from app.business.pqc.experiments.scheduler import verify_execution

    await verify_execution(run_id, manifest, cap, profile)
    records = snapshot["dataset"]["items"]
    root = files.run_directory(run_id)

    def generate():
        with native.execute(config["algorithm"], "keygen", output_refs=["public-key", "private-key"], cancellation_check=cancellation_check, process_observer=process_observer) as generated:
            public, metadata = generated.read("public-key"), generated.read("public-key.meta")
            files.write_once(root / "secrets/private-key", generated.read("private-key"))
            files.write_once(root / "secrets/private-key.meta", generated.read("private-key.meta"))
            return public, metadata, deepcopy(generated.result)

    public, metadata, key_proof = await asyncio.to_thread(generate)
    context = dict(
        schema_version="1.0.0",
        run_id=run_id,
        dataset_id=config["dataset_id"],
        dataset_digest=config["dataset_digest"],
        payer_id=records[0]["payer_id"],
        algorithm_id=config["algorithm"]["algorithm_id"],
        parameter_set_id=config["algorithm"]["parameter_set_id"],
        key_id="key-" + uuid4().hex,
        public_key_ref="public-key",
        public_key_format=manifest["key_format"]["public_key"],
        public_key_digest=hashlib.sha256(public).hexdigest(),
        tls_profile_id=config["tls_profile_id"],
        session_auth_ref="p05-client-auth",
        allowed_records=[dict(payment_id=r["payment_id"], record_digest=hashlib.sha256(encode_record(r)).hexdigest()) for r in records],
    )
    validate("run_context", context)
    register_context(context, config["algorithm"], records, public, metadata)
    await business.register_run_context(snapshot["actor"], context)
    files.write_once(root / "context.json", files.json_bytes(context))
    files.write_once(root / "keygen.json", files.json_bytes(key_proof))
    fields = {k: context[k] for k in CONTEXT_FIELDS}
    payloads = [encode_payload(fields, r) for r in records]
    return dict(context=context, records=records, payloads=payloads, manifest=manifest, capability=cap, native_runner=native)
