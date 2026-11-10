"""NGCC native signatures with independent provenance and existing cancellation."""

from __future__ import annotations

import json
from contextlib import ExitStack

from native.core.launcher import Execution, NativeRunner
from native.platform_support import environment_lock, library_name
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

from .build_native import binary_path, manifest, signatures, source_snapshot, verify_module
from .registry import ROOT, digest


class NgccRunner(NativeRunner):
    """Inherit the proven task, private-artifact and process-control protocol."""

    def __init__(self, row: dict) -> None:
        self.row = row
        self.binary = binary_path(row)
        self.manifests = [manifest(row)]
        self.registry_group = "ngcc"
        self.actual_implementation = "ref"
        validate("algorithm_manifest", self.manifests[0])
        if not self.binary.is_file() or self.binary.is_symlink():
            raise ContractError("NATIVE_UNAVAILABLE", "NGCC native signature runner has not been built")
        self.binary_sha256 = digest(self.binary)
        self._verify_provenance()
        self.build_id = "ngcc-" + self.binary_sha256[:24]
        self._initializing = True
        try:
            self._capabilities = self.selftest_capabilities()
        finally:
            self._initializing = False

    def _verify_provenance(self) -> None:
        try:
            proof = json.loads((self.binary.parent / "provenance.json").read_text())
            library = ROOT / ".runtime/crypto/install/lib/" / library_name("crypto", 3)
            lock = json.loads(environment_lock().read_text())
            if (
                proof["manifest"] != self.manifests[0]
                or proof["sources"] != source_snapshot(self.row)
                or proof["binary_sha256"] != self.binary_sha256
                or proof["config_sha256"] != digest(self.binary.parent / "config.h")
                or proof["module_sha256"] != self.row["module_sha256"]
                or proof["archive_sha256"] != self.row["archive_sha256"]
                or proof["libcrypto_sha256"] != digest(library)
                or digest(library) != lock["native_artifact_sha256"].get(str(library))
            ):
                raise ValueError("NGCC native provenance mismatch")
            verify_module(self.row)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            raise ContractError("SOURCE_UNVERIFIED", "NGCC native source/module/library provenance changed") from error

    def execute(self, triple: dict, operation: str, **kwargs) -> Execution:
        # The module is dynamically loaded in each child, so it must remain the
        # reviewed module even after this runner's initialization selftest.
        from .registry import PILOT

        if digest(PILOT / self.row["module"]) != self.row["module_sha256"]:
            raise ContractError("SOURCE_UNVERIFIED", "NGCC module changed after initialization")
        return super().execute(triple, operation, **kwargs)


def registrations() -> list[tuple[dict, dict]]:
    return [(row, manifest(row)) for row in signatures()]


def test() -> dict:
    """Exercise the shared message protocol; retain only non-secret evidence."""
    from .build_native import NATIVE

    results = []
    for row, declaration in registrations():
        runner = NgccRunner(row)
        triple = {key: declaration[key] for key in ("algorithm_id", "parameter_set_id", "implementation_id")}
        messages = {"empty": b"", "single": b"\0", "payload": b"NGCC native message batch integration"}
        outputs = [name + "-sig" for name in messages]
        with ExitStack() as stack:
            keys = stack.enter_context(runner.execute(triple, "keygen", output_refs=["public", "private"]))
            signed = stack.enter_context(
                runner.execute(
                    triple, "sign_batch", key_ref="private", message_refs=messages, output_refs=outputs, inputs={**messages, "private": keys.read("private"), "private.meta": keys.read("private.meta")}
                )
            )
            inputs = {**messages, "public": keys.read("public"), "public.meta": keys.read("public.meta"), **{name: signed.read(name) for name in outputs}}
            verified = stack.enter_context(runner.execute(triple, "verify_batch", key_ref="public", message_refs=messages, signature_refs=outputs, inputs=inputs))
            if not all(item["valid"] for item in verified.result["items"]):
                raise RuntimeError("NGCC native batch verification failed")
            changed = bytearray(inputs[outputs[-1]])
            changed[0] ^= 1
            inputs[outputs[-1]] = bytes(changed)
            invalid = stack.enter_context(runner.execute(triple, "verify_batch", key_ref="public", message_refs=messages, signature_refs=outputs, inputs=inputs))
            if [item["valid"] for item in invalid.result["items"]] != [True, True, False]:
                raise RuntimeError("NGCC native invalid signature classification failed")
        lifecycle = []
        try:
            with runner.execute(triple, "benchmark", iterations=10000, cancellation_check=lambda: True, process_observer=lifecycle.append):
                raise RuntimeError("NGCC native cancellation was ignored")
        except ContractError as error:
            if error.code != "CANCELLED":
                raise
        if not any(event.get("phase") == "reaped" for event in lifecycle):
            raise RuntimeError("Cancelled NGCC child was not reaped")
        results.append({
            "id": row["id"],
            "status": "pass",
            "binary_sha256": runner.binary_sha256,
            "module_sha256": row["module_sha256"],
            "checks": ["runtime selftest", "keygen", "three-message batch including empty", "tampered signature rejected", "cancellation reaped child"],
        })
    report = {"schema_version": 1, "scope": "NGCC native task ABI; not TLS qualification", "results": results}
    NATIVE.mkdir(parents=True, exist_ok=True)
    (NATIVE / "test-results.json").write_text(json.dumps(report, indent=2) + "\n")
    from .registry import PILOT

    (PILOT / "reports").mkdir(exist_ok=True)
    (PILOT / "reports/native-results.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    print(json.dumps(test()))
