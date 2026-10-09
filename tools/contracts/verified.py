"""Immutable internal values; HTTP inputs cannot construct verified instructions."""
from __future__ import annotations
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from .canonical_encoding import validate_payment
from .errors import ContractError

_VERIFICATION_SEAL = object()


@dataclass(frozen=True, init=False, slots=True)
class VerifiedInstruction:
    run_id: str
    dataset_id: str
    dataset_digest: str
    payment: Mapping
    payload_digest: str
    key_id: str
    algorithm_id: str
    parameter_set_id: str
    tls_profile_id: str

    def __init__(self, *, _seal=None, **fields):
        if _seal is not _VERIFICATION_SEAL:
            raise ContractError("UNAUTHORIZED", "VerifiedInstruction can only be minted by the verification pipeline")
        from .validate import validate
        validate("verified_instruction", fields)
        validate_payment(fields["payment"])
        for name, value in fields.items():
            object.__setattr__(self, name, MappingProxyType(dict(value)) if name == "payment" else value)

    def as_dict(self):
        return {name: dict(getattr(self, name)) if name == "payment" else getattr(self, name) for name in self.__dataclass_fields__}


def _mint_from_verified_payload(**fields):
    """Internal P05 import only, after native verification and full context checks.

    This function is never exposed as a route and is never called on input JSON.
    Test factories belong to tests/business/pqc, not this production module.
    """
    return VerifiedInstruction(_seal=_VERIFICATION_SEAL, **fields)


@dataclass(frozen=True, init=False, slots=True)
class VerifiedPacket:
    run_id: str
    packet_id: str
    request_id: str
    instructions: tuple[VerifiedInstruction, ...]
    rejections: tuple[Mapping, ...]
    gateway_context: Mapping

    def __init__(self, *, _seal=None, **fields):
        if _seal is not _VERIFICATION_SEAL:
            raise ContractError("UNAUTHORIZED", "VerifiedPacket can only be minted by the verification pipeline")
        instructions = fields.get("instructions", ())
        if any(type(item) is not VerifiedInstruction for item in instructions):
            raise ContractError("UNAUTHORIZED", "VerifiedPacket requires sealed instructions")
        from .validate import validate
        serialized = dict(fields)
        serialized["instructions"] = [item.as_dict() for item in instructions]
        serialized["rejections"] = [dict(item) for item in fields.get("rejections", ())]
        serialized["gateway_context"] = dict(fields.get("gateway_context", {}))
        validate("verified_packet", serialized)
        if any(item.run_id != fields["run_id"] for item in instructions):
            raise ContractError("RUN_CONTEXT_MISMATCH", "sealed instruction belongs to another Run")
        for name, value in fields.items():
            if name == "instructions":
                value = tuple(value)
            elif name == "rejections":
                value = tuple(MappingProxyType(dict(item)) for item in value)
            elif name == "gateway_context":
                value = MappingProxyType(dict(value))
            object.__setattr__(self, name, value)


def _mint_packet_from_verified(**fields):
    """P05 internal assembly after trusted gateway/context and per-item checks."""
    return VerifiedPacket(_seal=_VERIFICATION_SEAL, **fields)
