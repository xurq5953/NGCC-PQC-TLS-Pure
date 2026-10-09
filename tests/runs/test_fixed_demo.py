"""The internal demo permits only the Plan's exact first-item +1 fen edit."""

from __future__ import annotations

import base64
import json

import pytest

from app.business.pqc.transport.client import _validate_packet_context
from tests.tls.test_transport import _packet_and_context
from tools.contracts.canonical_encoding import decode_payload, encode_payload
from tools.contracts.errors import ContractError


def modified(delta=1, purpose=None):
    packet, context, _ = _packet_and_context()
    signed, payment = decode_payload(base64.b64decode(packet["records"][0]["payload_b64"]))
    payment["amount_fen"] += delta
    if purpose is not None:
        payment["purpose"] = purpose
    packet["records"][0]["payload_b64"] = base64.b64encode(encode_payload(signed, payment)).decode("ascii")
    return packet, context


def test_fixed_demo_requires_mode_and_exact_controlled_edit(monkeypatch) -> None:
    packet, context = modified()
    raw = json.dumps(packet).encode()
    monkeypatch.setenv("DEMO_MODE", "false")
    with pytest.raises(ContractError) as caught:
        _validate_packet_context(raw, context, "tls-classical-v1", fixed_demo_fault=True)
    assert caught.value.code == "UNAUTHORIZED"
    monkeypatch.setenv("DEMO_MODE", "true")
    with pytest.raises(ContractError) as caught:
        _validate_packet_context(raw, context, "tls-classical-v1")
    assert caught.value.code == "CONTENT_CONFLICT"
    checked, _, _ = _validate_packet_context(raw, context, "tls-classical-v1", fixed_demo_fault=True)
    assert checked == packet
    for delta, purpose in [(2, None), (1, "a different purpose")]:
        changed, ctx = modified(delta, purpose)
        with pytest.raises(ContractError) as caught:
            _validate_packet_context(json.dumps(changed).encode(), ctx, "tls-classical-v1", fixed_demo_fault=True)
        assert caught.value.code == "CONTENT_CONFLICT"
