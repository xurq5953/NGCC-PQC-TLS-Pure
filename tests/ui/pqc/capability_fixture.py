"""P08-G03 real-ASGI capability expansion fixture.

Granian imports :data:`app` as its ASGI target.  The target defers all
application, settings, and native-registry imports until ASGI startup, after
the parent has entered the owned private application runtime.  It then uses
the production P07 worker entrypoint and a real RegistryRunner backed by a
P04 provenance-checked isolated build root.  Only the in-memory Aigis
declaration list gains one schema-valid, intentionally unbuilt signature.

The private lifecycle report is a read-only observation outlet for the P08
gate.  No diagnostic HTTP route is added.  The report contains no credentials
or business data; ``create_run_boundary_calls`` must remain zero during the
browser scenario.
"""

from __future__ import annotations

import copy
import importlib
import json
import os
import stat
import threading
from pathlib import Path
from typing import Any

_FIXTURE_ALGORITHM = "aigis-sig-p08-unbuilt-fixture"
_FIXTURE_PARAMETER = "mode2-sm3-p08-fixture"
_FIXTURE_IMPLEMENTATION = "pqmagic-ref-p08-unbuilt"
_REPORT_ENV = "P08_G03_REPORT_PATH"
_APPLICATION_ENV = "P08_G03_APP_ROOT"
_FIXTURE_LOCK = threading.RLock()
_STATE: dict[str, Any] = {
    "status": "NOT_STARTED",
    "create_run_boundary_calls": 0,
    "isolated_build_root": None,
}
_REPORT_PATH: Path | None = None
_PATCHES: dict[str, Any] = {}


def _manifest_with_unbuilt_signature(source: dict[str, Any]) -> dict[str, Any]:
    """Clone a closed, production Aigis signature declaration verbatim apart
    from its unique identity fields.  RegistryRunner performs schema checks.
    """
    value = copy.deepcopy(source)
    value.update(
        algorithm_id=_FIXTURE_ALGORITHM,
        parameter_set_id=_FIXTURE_PARAMETER,
        implementation_id=_FIXTURE_IMPLEMENTATION,
        registration_id=(f"{_FIXTURE_ALGORITHM}:{_FIXTURE_PARAMETER}:{_FIXTURE_IMPLEMENTATION}"),
    )
    return value


def _private_report_path() -> Path:
    raw = os.environ.get(_REPORT_ENV)
    if not raw:
        raise RuntimeError(f"{_REPORT_ENV} must name the parent-owned private report file")
    path = Path(raw)
    if not path.is_absolute() or path.resolve(strict=False) != path or path.is_symlink():
        raise RuntimeError("P08-G03 report path must be absolute, canonical, and not symlinked")
    parent = path.parent
    info = parent.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700 or parent.resolve() != parent:
        raise RuntimeError("P08-G03 report parent must be an owned private mode-0700 directory")
    if path.exists():
        old = path.lstat()
        if not stat.S_ISREG(old.st_mode) or old.st_uid != os.getuid() or old.st_nlink != 1 or stat.S_IMODE(old.st_mode) != 0o600:
            raise RuntimeError("P08-G03 report target must be an owned mode-0600 regular file")
    return path


def _write_report() -> None:
    """Persist only fixture lifecycle metadata under the caller's private root."""
    if _REPORT_PATH is None:
        return
    if os.name != "posix":
        raise RuntimeError("P08-G03 private report requires the frozen POSIX runtime")
    payload = (
        json.dumps(
            {
                "schema_version": "1.0.0",
                "fixture": "P08-G03-capability-expansion",
                "pid": os.getpid(),
                "application_root": _STATE.get("application_root"),
                "isolated_build_root": _STATE.get("isolated_build_root"),
                "registry_groups": _STATE.get("registry_groups", []),
                "fixture_triple": {
                    "algorithm_id": _FIXTURE_ALGORITHM,
                    "parameter_set_id": _FIXTURE_PARAMETER,
                    "implementation_id": _FIXTURE_IMPLEMENTATION,
                },
                "capability_available": _STATE.get("capability_available"),
                "capability_reason_code": _STATE.get("capability_reason_code"),
                "create_run_boundary_calls": _STATE["create_run_boundary_calls"],
                "original_create_run_calls": 0,
                "status": _STATE["status"],
                "error_type": _STATE.get("error_type"),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(_REPORT_PATH, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("P08-G03 report descriptor changed its private file boundary")
        with os.fdopen(descriptor, "wb", closefd=False) as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
    finally:
        os.close(descriptor)


def lifecycle_snapshot() -> dict[str, Any]:
    """Return the same-process, read-only lifecycle/counter observation."""
    with _FIXTURE_LOCK:
        return copy.deepcopy(_STATE)


def read_lifecycle_report(path: str | Path | None = None) -> dict[str, Any]:
    """Read the private report without exposing it through the ASGI app."""
    target = Path(path) if path is not None else _REPORT_PATH
    if target is None:
        raise RuntimeError("P08-G03 has not initialized its private report path")
    if target.is_symlink() or target.resolve(strict=False) != target:
        raise RuntimeError("P08-G03 report reader refused a symlink or noncanonical path")
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 16 * 1024:
        raise RuntimeError("P08-G03 report reader refused unsafe file metadata")
    with target.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise RuntimeError("P08-G03 report changed while opening")
        value = json.loads(stream.read(16 * 1024 + 1).decode("utf-8", errors="strict"))
    if not isinstance(value, dict) or value.get("fixture") != "P08-G03-capability-expansion":
        raise RuntimeError("P08-G03 report has an unexpected shape")
    return value


def _application_root() -> Path:
    raw = os.environ.get(_APPLICATION_ENV)
    if not raw:
        raise RuntimeError(f"{_APPLICATION_ENV} must name the parent-owned application root")
    root = Path(raw)
    if not root.is_absolute() or root.resolve(strict=True) != root or root.is_symlink():
        raise RuntimeError("P08-G03 application root must be absolute, canonical, and not symlinked")
    if Path.cwd().resolve(strict=True) != root:
        raise RuntimeError("P08-G03 Granian cwd differs from the parent-owned application root")
    return root


def create_capability_fixture() -> tuple[Any, Path, Any]:
    """Build the production worker ASGI app and its isolated real registry.

    The caller must first establish the parent-owned private application cwd,
    settings environment, and lifecycle-report parent.  This function never
    changes cwd or environment and never removes the isolated build root; the
    parent owns its process and private-path cleanup.
    """
    global _REPORT_PATH
    with _FIXTURE_LOCK:
        if _STATE["status"] == "READY":
            return _PATCHES["app"], _PATCHES["isolated"], _PATCHES["registry"]
        if _STATE["status"] not in {"NOT_STARTED", "ERROR"}:
            raise RuntimeError("P08-G03 fixture lifecycle is already active")

        _REPORT_PATH = _private_report_path()
        root = _application_root()
        _STATE.update(
            status="INITIALIZING",
            application_root=str(root),
            isolated_build_root=None,
            registry_groups=[],
            capability_available=None,
            capability_reason_code=None,
            create_run_boundary_calls=0,
            error_type=None,
        )
        _write_report()

        try:
            # The production entrypoint configures the already parent-owned
            # private runtime and registers the real P07 routes.  It is
            # intentionally imported only after cwd/env preconditions pass.
            worker_entrypoint = importlib.import_module("worker.pqc.entrypoint")
            if os.environ.get("BASE_DIR") != str(root):
                raise RuntimeError("worker runtime settings do not match P08_G03_APP_ROOT")

            from app.business.pqc.business import repository as business_repository
            from app.business.pqc.orchestration import service as orchestration_service
            from native.core import launcher
            from native.external import registry as native_registry
            from native.external.registry import RegistryRunner
            from tests.native.expansion import gates as expansion
            from tools.contracts.errors import ContractError

            checks = expansion.GateChecks("P08-G03")
            isolated = expansion.isolated_extension_build_root(checks, ("pqfin-kem-native",))
            _STATE["isolated_build_root"] = str(isolated)
            _write_report()

            declaration_path = launcher.REPO / "native/external/pqmagic-aigis-sig/registrations.json"
            declaration_bytes = declaration_path.read_bytes()
            old_build_root = launcher.BUILD_ROOT
            old_load_json = native_registry.load_json
            old_service_runner = orchestration_service.runner
            old_create_run = business_repository.create_run
            _PATCHES.update(
                old_build_root=old_build_root,
                old_load_json=old_load_json,
                old_service_runner=old_service_runner,
                old_create_run=old_create_run,
                launcher=launcher,
                native_registry=native_registry,
                orchestration_service=orchestration_service,
                business_repository=business_repository,
            )

            def load_with_unbuilt_fixture(raw: bytes) -> Any:
                value = old_load_json(raw)
                if raw != declaration_bytes:
                    return value
                if not isinstance(value, list):
                    raise RuntimeError("production Aigis declarations are not a list")
                source = next((item for item in value if item.get("kind") == "signature"), None)
                if not isinstance(source, dict):
                    raise RuntimeError("production Aigis declarations have no signature template")
                if any(item.get("algorithm_id") == _FIXTURE_ALGORITHM or item.get("registration_id") == (f"{_FIXTURE_ALGORITHM}:{_FIXTURE_PARAMETER}:{_FIXTURE_IMPLEMENTATION}") for item in value):
                    raise RuntimeError("P08-G03 fixture identity collides with a production declaration")
                return [*value, _manifest_with_unbuilt_signature(source)]

            native_registry.load_json = load_with_unbuilt_fixture
            launcher.BUILD_ROOT = isolated
            registry = RegistryRunner()
            groups = {runner.registry_group for runner in registry.runners}
            if not {"baseline", "kem"} <= groups:
                raise RuntimeError("isolated registry did not retain real baseline and native KEM runners")

            fixture_matches = [
                (manifest, capability)
                for manifest in registry.manifests
                for capability in registry._capabilities
                if all(manifest.get(key) == capability.get(key) for key in ("algorithm_id", "parameter_set_id", "implementation_id"))
                and manifest.get("algorithm_id") == _FIXTURE_ALGORITHM
                and manifest.get("parameter_set_id") == _FIXTURE_PARAMETER
                and manifest.get("implementation_id") == _FIXTURE_IMPLEMENTATION
            ]
            if len(fixture_matches) != 1:
                raise RuntimeError("RegistryRunner did not discover exactly one P08 fixture capability")
            manifest, capability = fixture_matches[0]
            if (
                manifest.get("kind") != "signature"
                or manifest.get("entrypoint_id") != "p04-aigis-native-runner"
                or capability.get("declared") is not True
                or capability.get("built") is not False
                or capability.get("selftest_passed") is not False
                or capability.get("available") is not False
                or capability.get("reason_code") != "NATIVE_UNAVAILABLE"
            ):
                raise RuntimeError("P08 fixture did not remain a real schema-valid unavailable declaration")
            try:
                rejected = registry.execute(
                    {
                        "algorithm_id": _FIXTURE_ALGORITHM,
                        "parameter_set_id": _FIXTURE_PARAMETER,
                        "implementation_id": _FIXTURE_IMPLEMENTATION,
                    },
                    "keygen",
                    output_refs=["p08-fixture-public", "p08-fixture-private"],
                )
                rejected.close()
            except ContractError as error:
                if error.code != "NATIVE_UNAVAILABLE":
                    raise
            else:
                raise RuntimeError("RegistryRunner unexpectedly executed the unavailable P08 fixture")

            def count_create_run_boundary(*args: Any, **kwargs: Any) -> Any:
                # Never delegate: if a regression reaches this persistence
                # boundary, record the violation and stop before any DB write.
                with _FIXTURE_LOCK:
                    _STATE["create_run_boundary_calls"] += 1
                    _write_report()
                raise ContractError(
                    "P08_FIXTURE_CREATE_RUN_INTERCEPTED",
                    "P08-G03 stopped an unexpected business.create_run call before persistence",
                )

            launcher.BUILD_ROOT = isolated
            orchestration_service.runner = lambda: registry
            business_repository.create_run = count_create_run_boundary

            _PATCHES.update(
                app=worker_entrypoint.app,
                isolated=isolated,
                registry=registry,
            )
            _STATE.update(
                status="READY",
                registry_groups=sorted(groups),
                capability_available=False,
                capability_reason_code="NATIVE_UNAVAILABLE",
            )
            _write_report()
            return worker_entrypoint.app, isolated, registry
        except BaseException as error:
            _restore_patches()
            _STATE.update(status="ERROR", error_type=type(error).__name__)
            _write_report()
            raise


def _restore_patches() -> None:
    with _FIXTURE_LOCK:
        if not _PATCHES:
            return
        _PATCHES["launcher"].BUILD_ROOT = _PATCHES["old_build_root"]
        _PATCHES["native_registry"].load_json = _PATCHES["old_load_json"]
        _PATCHES["orchestration_service"].runner = _PATCHES["old_service_runner"]
        _PATCHES["business_repository"].create_run = _PATCHES["old_create_run"]
        _STATE["status"] = "STOPPED"
        _write_report()
        _PATCHES.clear()


class _LazyCapabilityASGI:
    """Import-safe Granian target that initializes only inside ASGI lifespan."""

    def __init__(self) -> None:
        self._application: Any = None
        self._lock = threading.Lock()

    def _get_application(self) -> Any:
        if self._application is not None:
            return self._application
        with self._lock:
            if self._application is None:
                self._application, _, _ = create_capability_fixture()
        return self._application

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        application = self._get_application()
        try:
            await application(scope, receive, send)
        finally:
            if scope.get("type") == "lifespan":
                _restore_patches()


app = _LazyCapabilityASGI()
