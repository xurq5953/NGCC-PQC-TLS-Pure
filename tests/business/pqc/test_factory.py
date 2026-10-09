"""Test-only factory for P05-sealed instructions used by P06 isolation tests."""

from __future__ import annotations

import hashlib
from copy import deepcopy
from typing import Any
from uuid import uuid4

from tests.business.pqc.fixtures import load_example
from tools.contracts import canonical_encoding
from tools.contracts.verified import VerifiedInstruction, _mint_from_verified_payload


def new_uuid() -> str:
    return str(uuid4())


def make_run_config(dataset: dict[str, Any], run_id: str | None = None) -> dict[str, Any]:
    value = load_example("run_config")
    value["run_id"] = run_id or new_uuid()
    value["dataset_id"] = dataset["dataset_id"]
    value["dataset_digest"] = dataset["dataset_digest"]
    value["generator_version"] = dataset["generator_version"]
    return value


def make_context(dataset: dict[str, Any], config: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    value = load_example("run_context")
    value.update({
        "run_id": config["run_id"],
        "dataset_id": dataset["dataset_id"],
        "dataset_digest": dataset["dataset_digest"],
        "payer_id": dataset["items"][0]["payer_id"],
        "algorithm_id": config["algorithm"]["algorithm_id"],
        "parameter_set_id": config["algorithm"]["parameter_set_id"],
        "tls_profile_id": config["tls_profile_id"],
        "allowed_records": [
            {
                "payment_id": item["payment_id"],
                "record_digest": hashlib.sha256(canonical_encoding.encode_record(item)).hexdigest(),
            }
            for item in dataset["items"]
        ],
    })
    value.update(overrides)
    return value


def make_verified_instruction(
    context: dict[str, Any],
    payment: dict[str, Any],
    *,
    payload_digest: str | None = None,
) -> VerifiedInstruction:
    """Mint a real exact-class sealed test value; no cryptographic claim is made."""
    selected = {name: context[name] for name in canonical_encoding.CONTEXT_FIELDS}
    digest = payload_digest or hashlib.sha256(canonical_encoding.encode_payload(selected, payment)).hexdigest()
    return _mint_from_verified_payload(
        run_id=context["run_id"],
        dataset_id=context["dataset_id"],
        dataset_digest=context["dataset_digest"],
        payment=deepcopy(payment),
        payload_digest=digest,
        key_id=context["key_id"],
        algorithm_id=context["algorithm_id"],
        parameter_set_id=context["parameter_set_id"],
        tls_profile_id=context["tls_profile_id"],
    )


def make_item_result(payment_id: str, state: str, *, valid=None, reason_code=None, payload_digest=None) -> dict[str, Any]:
    return {
        "payment_id": payment_id,
        "state": state,
        "valid": valid,
        "duplicate": False,
        "reason_code": reason_code,
        "payload_digest": payload_digest,
    }


def make_attempt(run_id: str, payment_ids: list[str], *, duplicate: bool = False, state: str = "CONFIRMED") -> dict[str, Any]:
    value = {
        "attempt_id": new_uuid(),
        "run_id": run_id,
        "packet_id": new_uuid(),
        "request_id": new_uuid(),
        "state": state,
        "duplicate": duplicate,
        "payment_ids": list(payment_ids),
        "started_at": "2026-10-02T08:30:00Z",
        "ended_at": "2026-10-02T08:30:01Z",
        "reason_code": None,
        "http_status": 200 if state == "CONFIRMED" else None,
    }
    if state == "UNKNOWN":
        value["reason_code"] = "TLS_TRANSPORT_ERROR"
        value["http_status"] = None
    elif state == "TRANSPORT_FAILED":
        value["reason_code"] = "TLS_TRANSPORT_ERROR"
        value["http_status"] = None
    elif state == "SENT":
        value["ended_at"] = None
    return value
