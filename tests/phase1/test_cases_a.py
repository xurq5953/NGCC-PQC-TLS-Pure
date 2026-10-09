"""Pure helper checks for lane-A packet, registry, and artifact inputs."""

from __future__ import annotations

import base64
import copy
import hashlib
import uuid

import pytest

from tests.phase1.cases_a import decode_artifact, packet_variant, unbuilt_signature_manifest


def _packet() -> dict:
    return {
        "run_id": str(uuid.uuid4()),
        "packet_id": str(uuid.uuid4()),
        "request_id": str(uuid.uuid4()),
        "records": [
            {
                "payment_id": "synthetic-payment-1",
                "payload_b64": base64.b64encode(b"canonical-payload").decode("ascii"),
                "signature_b64": base64.b64encode(b"real-signature-bytes").decode("ascii"),
            },
            {
                "payment_id": "synthetic-payment-2",
                "payload_b64": base64.b64encode(b"second-payload").decode("ascii"),
                "signature_b64": base64.b64encode(b"second-signature").decode("ascii"),
            },
        ],
    }


def test_packet_variant_changes_one_controlled_signature_byte_only() -> None:
    packet = _packet()
    original = copy.deepcopy(packet)
    variant = packet_variant(packet, mutate_signature=True)

    assert packet == original
    assert variant["run_id"] == packet["run_id"]
    assert variant["packet_id"] != packet["packet_id"]
    assert variant["request_id"] != packet["request_id"]
    assert len(variant["records"]) == 1
    assert variant["records"][0]["payment_id"] == packet["records"][0]["payment_id"]
    assert variant["records"][0]["payload_b64"] == packet["records"][0]["payload_b64"]
    original_signature = base64.b64decode(packet["records"][0]["signature_b64"], validate=True)
    changed_signature = base64.b64decode(variant["records"][0]["signature_b64"], validate=True)
    assert changed_signature[0] == original_signature[0] ^ 1
    assert changed_signature[1:] == original_signature[1:]


def test_packet_variant_binds_run_override_and_replaces_a_real_signature() -> None:
    packet = _packet()
    other_run = str(uuid.uuid4())
    signature = b"signature-from-another-native-key"

    variant = packet_variant(packet, run_id=other_run, signature=signature)

    assert packet["run_id"] != other_run
    assert variant["run_id"] == other_run
    assert len(variant["records"]) == 1
    assert variant["records"][0]["payload_b64"] == packet["records"][0]["payload_b64"]
    assert base64.b64decode(variant["records"][0]["signature_b64"], validate=True) == signature


@pytest.mark.parametrize(
    "kwargs",
    [
        {"signature": b"replacement", "mutate_signature": True},
        {"signature": b""},
    ],
)
def test_packet_variant_rejects_ambiguous_or_empty_signature_input(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        packet_variant(_packet(), **kwargs)


def test_unbuilt_manifest_preserves_closed_registration_and_changes_exact_triple() -> None:
    source = {
        "algorithm_id": "aigis-sig",
        "parameter_set_id": "mode2-sm3",
        "implementation_id": "pqmagic-ref",
        "registration_id": "aigis-sig:mode2-sm3:pqmagic-ref",
        "kind": "signature",
        "entrypoint_id": "p04-aigis-native-runner",
        "operations": ["keygen", "sign_batch", "verify_batch", "benchmark"],
    }
    before = copy.deepcopy(source)

    fixture = unbuilt_signature_manifest(source)

    assert source == before
    assert fixture["registration_id"] == ":".join((fixture["algorithm_id"], fixture["parameter_set_id"], fixture["implementation_id"]))
    assert fixture["kind"] == source["kind"]
    assert fixture["entrypoint_id"] == source["entrypoint_id"]
    assert fixture["operations"] == source["operations"]
    assert fixture["algorithm_id"] != source["algorithm_id"]
    assert fixture["parameter_set_id"] != source["parameter_set_id"]
    assert fixture["implementation_id"] != source["implementation_id"]


def test_decode_artifact_checks_base64_size_and_sha256() -> None:
    raw = b"exact public artifact bytes"
    value = {
        "encoding": "base64",
        "content_b64": base64.b64encode(raw).decode("ascii"),
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    assert decode_artifact(value) == raw

    with pytest.raises(ValueError):
        decode_artifact({**value, "size_bytes": len(raw) + 1})
    with pytest.raises(ValueError):
        decode_artifact({**value, "sha256": "0" * 64})
    with pytest.raises(ValueError):
        decode_artifact({**value, "content_b64": "%%"})
