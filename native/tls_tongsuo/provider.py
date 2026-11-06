"""Compile the common Reference provider against Tongsuo's ABI and headers."""

import json

from native.tls_reference.provider import build

from .build import RUNTIME

if __name__ == "__main__":
    report = build(runtime=RUNTIME, backend_id="tongsuo")
    print(json.dumps({"backend_id": report["backend_id"], "algorithm_ids": report["algorithm_ids"]}, indent=2))
