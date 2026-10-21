"""Thin shared access to the project's existing registered native adapters."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any

from native.core.process_control import execution_scope
from native.external.registry import RegistryRunner
from tools.contracts.errors import ContractError

from .store import Store
from .types import TRIPLE

NATIVE_LOCK = threading.RLock()


@lru_cache(maxsize=1)
def runner() -> RegistryRunner:
    return RegistryRunner()


def compute_ns(result: dict, name: str) -> tuple[str | None, str | None]:
    rows = result.get("items")
    if not isinstance(rows, list) or not rows:
        return None, "NOT_MEASURED"
    values = []
    for row in rows:
        value = row.get(name)
        reason = row.get("timing_reasons", {}).get(name)
        if type(value) is not int or value < 0 or reason is not None:
            return None, reason or "NOT_MEASURED"
        values.append(value)
    return str(sum(values)), None


class NativeAdapter:
    def __init__(self, selection: dict, store: Store, case_path: Path, *, cancellation_check: Callable[[], bool] | None = None, process_observer: Callable | None = None) -> None:
        if set(selection) != set(TRIPLE):
            raise ContractError("UNKNOWN_IMPLEMENTATION", "An exact signature triple is required")
        self.selection, self.store, self.case_path = dict(selection), store, case_path
        self.cancellation_check, self.process_observer = cancellation_check, process_observer
        with NATIVE_LOCK, execution_scope(cancellation_check=cancellation_check, process_observer=process_observer):
            self.runner = runner()
        manifest = next((item for item in self.runner.manifests if all(item[key] == selection[key] for key in TRIPLE)), None)
        if manifest is None or manifest["kind"] != "signature" or not {"keygen", "sign_batch", "verify_batch"} <= set(manifest["operations"]):
            raise ContractError("UNKNOWN_IMPLEMENTATION", "The registered selection cannot sign and verify messages")
        self.manifest = deepcopy(manifest)
        self.capability = deepcopy(next(item for item in self.runner._capabilities if all(item[key] == selection[key] for key in TRIPLE)))
        if not self.capability["available"]:
            raise ContractError(self.capability["reason_code"] or "NATIVE_UNAVAILABLE", "Native signature implementation is unavailable")

    def execute(self, operation: str, **kwargs: Any) -> Any:
        return self.runner.execute(self.selection, operation, cancellation_check=self.cancellation_check, process_observer=self.process_observer, **kwargs)

    def keygen(self) -> None:
        with NATIVE_LOCK, self.execute("keygen", output_refs=["public-key", "private-key"]) as execution:
            if execution.result.get("status") != "PROCESSED":
                raise ContractError("NATIVE_FAILURE", "Native message key generation failed")
            for name in ("public-key", "public-key.meta"):
                self.store.write(self.case_path / name, execution.read(name))
            for name in ("private-key", "private-key.meta"):
                self.store.write(self.case_path / "secrets" / name, execution.read(name))

            def timing_text(value: Any, key: str = "") -> Any:
                if isinstance(value, dict):
                    return {name: timing_text(item, name) for name, item in value.items()}
                if isinstance(value, list):
                    return [timing_text(item) for item in value]
                return str(value) if key.endswith("_ns") and type(value) is int else value

            self.store.write_json(self.case_path / "keygen.json", timing_text(execution.result))

    def sign(self, payloads: Sequence[bytes]) -> tuple[list[bytes], str | None, str | None]:
        if len(payloads) != 100:
            raise ContractError("NATIVE_INPUT_INVALID", "Each native batch must contain 100 messages")
        messages = [f"message-{index}" for index in range(100)]
        signatures = [f"signature-{index}" for index in range(100)]
        inputs = {
            "private-key": self.store.read(self.case_path / "secrets/private-key"),
            "private-key.meta": self.store.read(self.case_path / "secrets/private-key.meta", 4096),
            **dict(zip(messages, payloads)),
        }
        try:
            with NATIVE_LOCK, self.execute("sign_batch", key_ref="private-key", message_refs=messages, output_refs=signatures, inputs=inputs) as execution:
                if execution.result.get("status") != "PROCESSED" or len(execution.result.get("items", [])) != 100:
                    raise ContractError("NATIVE_FAILURE", "Native message signing did not process the complete batch")
                values = [execution.read(ref) for ref in signatures]
                timing, reason = compute_ns(execution.result, "sign_compute_ns")
                return values, timing, reason
        finally:
            inputs.clear()

    def verify(self, payloads: Sequence[bytes], signatures: Sequence[bytes]) -> tuple[list[bool], str | None, str | None]:
        if len(payloads) != 100 or len(signatures) != 100:
            raise ContractError("NATIVE_INPUT_INVALID", "Each native verification batch must contain 100 items")
        messages = [f"message-{index}" for index in range(100)]
        refs = [f"signature-{index}" for index in range(100)]
        inputs = {
            "public-key": self.store.read(self.case_path / "public-key"),
            "public-key.meta": self.store.read(self.case_path / "public-key.meta", 4096),
            **dict(zip(messages, payloads)),
            **dict(zip(refs, signatures)),
        }
        with NATIVE_LOCK, self.execute("verify_batch", key_ref="public-key", message_refs=messages, signature_refs=refs, inputs=inputs) as execution:
            rows = execution.result.get("items", [])
            if execution.result.get("status") != "PROCESSED" or len(rows) != 100 or any(type(item.get("valid")) is not bool for item in rows):
                raise ContractError("NATIVE_FAILURE", "Native verification did not return a complete decision set")
            timing, reason = compute_ns(execution.result, "verify_compute_ns")
            return [item["valid"] for item in rows], timing, reason
