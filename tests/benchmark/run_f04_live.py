"""F04's 12-case/60-repeat real experiment, wrong-CA fixture and F03 history."""

from __future__ import annotations

import argparse
import csv
import io
import json
import subprocess
from uuid import uuid4

from profiles.tls import benchmark_gateway as gateway
from tests.benchmark.run_f02_live import ROOT, Client
from tools.transport.curl import _safe_environment


def wrong_ca() -> list[dict]:
    results = []
    for row in gateway.registry():
        binary, _, _ = gateway.client_material(row["id"])
        value = subprocess.run(
            [
                str(binary),
                "--disable",
                "--silent",
                "--show-error",
                "--proxy",
                "",
                "--noproxy",
                "*",
                "--tlsv1.3",
                "--tls-max",
                "1.3",
                "--http1.1",
                "--tls13-ciphers",
                "TLS_AES_128_GCM_SHA256",
                "--curves",
                row["expected_group"],
                "--cacert",
                str(gateway.base.RUNTIME.parent / "tls-base/wrong-ca.pem"),
                "--connect-timeout",
                "10",
                "--max-time",
                "15",
                "--output",
                "/dev/null",
                f"https://localhost:{row['port']}{gateway.RECEIVER_PATH}",
            ],
            capture_output=True,
            env=_safe_environment(),
            timeout=20,
        )
        assert value.returncode == 60, {"profile": row["id"], "exit_code": value.returncode}
        results.append({"profile_id": row["id"], "curl_exit_code": value.returncode, "wrong_ca_rejected": True})
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--group-id")
    parser.add_argument("--f03-group", default="8bac57fd-9ed1-4ebe-9013-dad61d680d18")
    args = parser.parse_args()
    c = Client()
    old = c.call("GET", ROOT + "/experiments/" + args.f03_group)
    old_summary = old["summary"]
    assert old["status"] == "completed" and old_summary["success"] == 30 and old_summary["confirmed_count"] == 3000
    options = c.call("GET", ROOT + "/options")
    assert len(options["bindings"]) == 4 and all(row["available"] for row in options["bindings"])
    signature = next(
        row["selection"] for row in options["signatures"] if row["selection"]["algorithm_id"] == "ml-dsa" and row["selection"]["parameter_set_id"] == "65" and row["capability"]["available"]
    )
    draft = {
        "spec_version": "bench-1",
        "dataset": {"source": "auto", "dataset_id": None},
        "message_signatures": [signature],
        "key_establishment_ids": ["ke-x25519", "ke-x25519-mlkem768"],
        "tls_authentication_ids": ["auth-ecdsa-p256", "auth-mldsa65"],
        "network_profile_ids": ["local", "delay20", "limited"],
        "repetitions": 5,
    }
    if args.group_id:
        group_id = args.group_id
    else:
        preview = c.call("POST", ROOT + "/preview", draft)
        assert preview["case_count"] == 12 and preview["planned_repeats"] == 60
        group_id = c.call("POST", ROOT + "/experiments", {"client_request_id": str(uuid4()), "draft": draft})["group_id"]
        print(json.dumps({"group_id": group_id, "planned_repeats": 60}), flush=True)
    group = c.wait(group_id)
    assert group["status"] in {"completed", "completed_with_failures"}, group.get("error")
    assert len(group["cases"]) == 12
    samples = c.call("GET", ROOT + "/experiments/" + group_id + "/samples?page_size=100")["items"]
    assert len(samples) == 60
    successes = [row for row in samples if row["status"] == "success"]
    assert {row["tls_authentication_id"] for row in successes} == {"auth-ecdsa-p256", "auth-mldsa65"}
    runtimes = {case["tls_profile"]["runtime_id"] for case in group["cases"]}
    assert len(runtimes) == 1
    for case in group["cases"]:
        profile = case["tls_profile"]
        cert = profile["certificate"]
        expected = "mldsa65" if case["tls_authentication_id"] == "auth-mldsa65" else "ecdsa_secp256r1_sha256"
        assert profile["probe"]["probe_certificate_verify_scheme"] == expected
        assert cert["sent_chain_certificates"] == 1 and cert["sent_chain_der_bytes"] == cert["leaf_der_bytes"]
        assert cert["ca_public_key_type"] == "ECDSA P-256" and cert["issuer_signature_algorithm"] == "ecdsa-with-SHA256"
    for sample in successes:
        tls = sample["tls_evidence"]
        assert tls["observed_certificate_verify_scheme"] is None and tls["observed_certificate_verify_reason"] == "not_exposed_by_transport"
        assert sample["confirmed_count"] == 100 and tls["client_peer_verified"] and tls["client_hostname_verified"]
    exported = c.call("GET", ROOT + "/experiments/" + group_id + "?representation=csv")
    rows = list(csv.DictReader(io.StringIO(exported["content"])))
    assert len(rows) == 60 and {row["configured_authentication_id"] for row in rows} == {"auth-ecdsa-p256", "auth-mldsa65"}
    assert all(row["observed_certificate_verify_scheme"] == "" for row in rows)
    negative = wrong_ca()
    assert c.call("GET", ROOT + "/experiments/" + args.f03_group)["summary"] == old_summary
    from benchmark.store import Store

    s = Store()
    assert s.read_json(s.group_path(group_id) / "network/lease.json")["closed"] is True
    print(
        json.dumps({
            "group_id": group_id,
            "case_count": 12,
            "summary": group["summary"],
            "runtime_count": len(runtimes),
            "csv_rows": len(rows),
            "wrong_ca": negative,
            "f03_history_unchanged": True,
            "network_cleaned": True,
        })
    )


if __name__ == "__main__":
    main()
