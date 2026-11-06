"""Check SM2 EVP separately from its unavailable TLS SignatureScheme."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from profiles.tls.backends import reference

from .handshake import LEGACY_OPENSSL


def probe() -> dict:
    executable = LEGACY_OPENSSL.prefix() / "bin/openssl"
    env = LEGACY_OPENSSL.environment()
    if not Path(env["OPENSSL_CONF"]).exists():
        env["OPENSSL_CONF"] = "/dev/null"

    def run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run([str(executable), *args], env=env, text=True, capture_output=True, timeout=30, check=check)

    with tempfile.TemporaryDirectory(prefix="ngcc-sm2-probe-") as folder:
        path = Path(folder)
        key, public, message, signature = (path / name for name in ("key.pem", "public.pem", "message.bin", "signature.bin"))
        message.write_bytes(b"NGCC portable-C SM2 EVP capability probe\n")
        run(["genpkey", "-algorithm", "SM2", "-out", str(key)])
        run(["pkey", "-in", str(key), "-pubout", "-out", str(public)])
        common = ["-rawin", "-digest", "sm3", "-pkeyopt", "distid:1234567812345678", "-in", str(message)]
        run(["pkeyutl", "-sign", "-inkey", str(key), *common, "-out", str(signature)])
        run(["pkeyutl", "-verify", "-pubin", "-inkey", str(public), *common, "-sigfile", str(signature)])
        message.write_bytes(b"altered probe input")
        rejected = run(["pkeyutl", "-verify", "-pubin", "-inkey", str(public), *common, "-sigfile", str(signature)], check=False)
        if rejected.returncode == 0:
            raise RuntimeError("SM2 verification accepted altered input")
    schemes = run(["list", "-tls-signature-algorithms", "-tls1_3"]).stdout
    rejected_scheme = run(["s_client", "-tls1_3", "-sigalgs", "sm2sig_sm3", "-connect", "127.0.0.1:1"], check=False)
    if "sm2" in schemes.lower() or "SSL_CONF_cmd" not in rejected_scheme.stderr:
        raise RuntimeError("SM2 TLS capability changed; re-evaluate the catalog")
    report = {
        "schema": "tls-reference-probe-1",
        "backend_id": reference.BACKEND_ID,
        "openssl": run(["version"]).stdout.strip(),
        "sm2": {"evp_sign_verify": "pass", "altered_message_rejected": True, "tls13_signature_scheme": "unsupported", "reason": reference.SM2_UNAVAILABLE_REASON},
        "tls13_groups": run(["list", "-tls-groups", "-tls1_3"]).stdout.strip(),
        "tls13_signature_schemes": schemes.strip(),
        "provider_loaded": Path(env["OPENSSL_CONF"]).name == "oqs-provider.cnf",
        "runtime_reports": reference.runtime_facts(LEGACY_OPENSSL.prefix().parent)["reports"] if (LEGACY_OPENSSL.prefix().parent / "validation-report.json").is_file() else {},
    }
    (LEGACY_OPENSSL.prefix().parent / "capability-probe.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


if __name__ == "__main__":
    print(json.dumps(probe(), indent=2, ensure_ascii=False))
