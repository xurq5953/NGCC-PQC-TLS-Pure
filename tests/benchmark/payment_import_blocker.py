"""Test-only import firewall for the explicit pure assembly check."""

from __future__ import annotations

import importlib.abc
import os
import sys

FORBIDDEN = ("applications.payment", "app.business.pqc.business", "app.business.pqc.bank_transport", "app.business.pqc.domain", "app.business.pqc.experiments")


class PaymentImportBlocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname: str, path: object = None, target: object = None) -> None:
        if any(fullname == name or fullname.startswith(name + ".") for name in FORBIDDEN):
            raise ImportError("Pure benchmark imported forbidden payment module: " + fullname)
        return None


def install() -> None:
    os.environ.update(PQC_PAYMENT_ENABLED="false", PQC_LEGACY_HISTORY_ENABLED="false")
    sys.meta_path.insert(0, PaymentImportBlocker())


def assert_clean() -> None:
    found = [name for name in sys.modules if any(name == prefix or name.startswith(prefix + ".") for prefix in FORBIDDEN)]
    if found:
        raise AssertionError("Forbidden pure-mode modules: " + ", ".join(sorted(found)))


def configure_bound_test_process() -> None:
    """Independent test process, existing bound application; no rebind or migration."""
    from urllib.parse import urlsplit, urlunsplit

    from worker.pqc import runtime

    runtime.bank.APPLICATION = runtime.bank.RUNTIME / "application-p10-main"
    original = runtime.bank.redis_url()
    parsed = urlsplit(original)
    runtime.bank.redis_url = lambda: urlunsplit(parsed._replace(path="/12"))
    runtime.configure()
    from app.business.pqc.orchestration import runtime_files

    runtime_files.RUNS = runtime.bank.RUNTIME / "runs-p10-main"


if __name__ == "__main__":
    install()
    configure_bound_test_process()
    from app.business.pqc.entrypoint import app  # noqa: F401
    from worker.pqc import benchmark_worker  # noqa: F401

    assert_clean()
    print('{"pure_assembly":"imports_verified","forbidden_modules":0,"actual_tls_repeat":"not_run"}')
