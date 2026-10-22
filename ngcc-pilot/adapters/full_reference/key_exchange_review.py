"""Keep independent key-exchange submissions separate from the KEM ABI."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

PILOT = Path(__file__).resolve().parents[2]


def main() -> None:
    rows = json.loads((PILOT / "catalogue-key-exchange.json").read_text())["algorithms"]
    for row in rows:
        interfaces = {}
        backends = {}
        with zipfile.ZipFile(PILOT / row["archive"]) as archive:
            for name in archive.namelist():
                if not re.search(r"reference|/ref/", name, re.I) or not name.lower().endswith((".c", ".h", "makefile")):
                    continue
                if archive.getinfo(name).file_size > 200_000:
                    continue
                content = archive.read(name).decode("utf-8", "replace").splitlines()
                if name.endswith("KEX_AlgorithmInstance.h") and len(interfaces) < 2:
                    interfaces[name] = [f"{i}: {line.strip()}" for i, line in enumerate(content, 1) if re.search(r"kex_|shared|message|keygen|round|protocol", line, re.I)][:45]
                if Path(name).name in {"auxfunc.c", "auxfunc.h", "drng.c", "drng.h", "fips202.c", "fips202.h"}:
                    continue
                hits = [
                    f"{i}: {line.strip()}"
                    for i, line in enumerate(content, 1)
                    if re.search(r"\bpseudoXOF\s*\(|\bpseudohash\s*\(|\bsm3hash\s*\(|USE_SHA3|DKE_HASH|USE_API_PKC|SYMMETRIC.*SHAKE|SHAKE.*BACKEND", line)
                ]
                if hits and len(backends) < 12:
                    backends[name] = hits[:15]
        row.update(
            tls_eligible=False,
            adapter_status="separate_protocol_interface",
            blocked_code="independent_key_exchange_protocol",
            blocked_reason="独立密钥交换协议，接口包含会话消息/状态；当前 TLS 适配层仅支持签名与 KEM，未将其冒充 KEM。",
            interface_evidence=interfaces,
            reference_backend_evidence=backends,
            reference_review_status="source_interface_review_only",
            note="Some submissions include selectable SHAKE/SHA3 reference code. "
            "This interface review does not claim that those algorithms are defective or ICCS-only; "
            "protocol binding and primitive validation remain separate work.",
        )
    (PILOT / "reports/key-exchange-inventory.json").write_text(
        json.dumps({"total": len(rows), "downloaded": sum(r["download_status"] == "pass" for r in rows), "algorithms": rows}, ensure_ascii=False, indent=2) + "\n"
    )
    for row in rows:
        print(row["family"], json.dumps(row["reference_backend_evidence"], ensure_ascii=False))


if __name__ == "__main__":
    main()
