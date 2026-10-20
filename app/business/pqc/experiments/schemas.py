"""Strict HTTP boundary; alias collisions remain extra fields and are rejected."""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, StrictInt, field_validator

from app.utils import SchemaBase


class ControlRequest(SchemaBase):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)
    control_contract_version: Literal["1.1.0"]


class ManagedDatasetRequest(ControlRequest):
    client_request_id: str
    counts: list[StrictInt]
    name_prefix: str = Field(default="", max_length=64)

    @field_validator("name_prefix", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class SignatureRequest(SchemaBase):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)
    algorithm_id: str
    parameter_set_id: str
    implementation_id: str


class SelectionRequest(ControlRequest):
    dataset_ids: list[str]
    signatures: list[SignatureRequest]
    key_establishment_ids: list[str]
    scenarios: list[Literal["normal", "first-amount-plus-one"]]


class ExperimentCreateRequest(SelectionRequest):
    client_request_id: str
    preview_hash: str
