"""Private real-key fixtures; never imported by production routes."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from dataclasses import dataclass

from app.business.pqc.bank_transport.storage import private_dir, register_context, write_once
from native.external.registry import RegistryRunner
from profiles.tls.gateway import RUNTIME
from tools.contracts.canonical_encoding import CONTEXT_FIELDS, dataset_digest, encode_payload, encode_record


@dataclass(frozen=True)
class Fixture:
    context: dict
    triple: dict
    records: list[dict]
    public_key: bytes
    public_metadata: bytes
    private_key: bytes
    private_metadata: bytes
    native: object


def create_fixture(profile_id, *, triple=None, records=None):
    native = RegistryRunner()
    if triple is None:
        manifest = next(item for item in native.manifests if item["kind"] == "signature")
        triple = {key: manifest[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")}
    else:
        manifest = next(item for item in native.manifests if all(item.get(k) == v for k, v in triple.items()))
    if manifest["kind"] != "signature":
        raise ValueError("Fixture requires a payment signature registration")
    records = records or [{"payment_id": "payment-001", "payer_id": "enterprise-test-001", "payee_id": "payee-test-001", "amount_fen": 123456, "currency": "CNY", "purpose": "模拟企业批量付款"}]
    with native.execute(triple, "keygen", output_refs=["public-key", "private-key"]) as keys:
        public, private = keys.read("public-key"), keys.read("private-key")
        public_meta, private_meta = keys.read("public-key.meta"), keys.read("private-key.meta")
    context = {
        "schema_version": "1.0.0",
        "run_id": str(uuid.uuid4()),
        "dataset_id": str(uuid.uuid4()),
        "dataset_digest": dataset_digest(records),
        "payer_id": records[0]["payer_id"],
        **{k: triple[k] for k in ("algorithm_id", "parameter_set_id")},
        "key_id": "key-" + uuid.uuid4().hex,
        "public_key_ref": "p05-fixture-public-key",
        "public_key_format": manifest["key_format"]["public_key"],
        "public_key_digest": hashlib.sha256(public).hexdigest(),
        "tls_profile_id": profile_id,
        "session_auth_ref": "p05-experiment-session-v1",
        "allowed_records": [{"payment_id": r["payment_id"], "record_digest": hashlib.sha256(encode_record(r)).hexdigest()} for r in records],
    }
    register_context(context, triple, records, public, public_meta)
    return Fixture(context, triple, records, public, public_meta, private, private_meta, native)


def signed_packet(fixture, *, records=None, signed_context=None):
    context = signed_context or {key: fixture.context[key] for key in CONTEXT_FIELDS}
    records = records or fixture.records
    inputs = {"private-key": fixture.private_key, "private-key.meta": fixture.private_metadata}
    refs = []
    outputs = []
    payloads = []
    for index, record in enumerate(records):
        ref = f"message-{index}"
        refs.append(ref)
        outputs.append(f"signature-{index}")
        payload = encode_payload(context, record)
        payloads.append(payload)
        inputs[ref] = payload
    with fixture.native.execute(fixture.triple, "sign_batch", key_ref="private-key", message_refs=refs, output_refs=outputs, inputs=inputs) as signed:
        wire = [
            {"payment_id": r["payment_id"], "payload_b64": base64.b64encode(p).decode(), "signature_b64": base64.b64encode(signed.read(outputs[i])).decode()}
            for i, (r, p) in enumerate(zip(records, payloads))
        ]
    return {"run_id": fixture.context["run_id"], "packet_id": str(uuid.uuid4()), "request_id": str(uuid.uuid4()), "records": wire}


def packet_file(packet):
    root = RUNTIME / "test-packets"
    private_dir(root)
    path = root / (uuid.uuid4().hex + ".json")
    write_once(path, json.dumps(packet, separators=(",", ":")).encode("ascii"))
    return path
