"""Verify existing evidence and add explicit provenance without rebuilding the module."""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

from build import ADAPTER_INPUT_HASHES, ARCHIVE_HASH, HERE, LEGACY, PILOT, REFERENCE, SOURCES, write


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def finalize() -> None:
    row = json.loads((HERE / "result.json").read_text(encoding="utf-8"))[0]
    evidence = HERE / "evidence"
    build = HERE / "build/original"
    build_record = json.loads((evidence / "original-build.json").read_text(encoding="utf-8"))
    primitive = json.loads((evidence / "original-primitive.json").read_text(encoding="utf-8"))
    raw = json.loads((evidence / "original-raw.json").read_text(encoding="utf-8"))
    archive_path = PILOT / row["archive"]
    if digest(archive_path) != ARCHIVE_HASH or digest(PILOT / row["module"]) != row["module_sha256"]:
        raise RuntimeError("Archive or tested module digest changed")
    with zipfile.ZipFile(archive_path) as archive:
        for name, expected in build_record["source_sha256"].items():
            if hashlib.sha256(archive.read(REFERENCE + "/" + name)).hexdigest() != expected or digest(build / "source" / name) != expected:
                raise RuntimeError("Official Reference source changed: " + name)
        specification_hash = hashlib.sha256(archive.read("Algorithm specifications.pdf")).hexdigest()
    for name, expected in ADAPTER_INPUT_HASHES.items():
        if digest(LEGACY / name) != expected:
            raise RuntimeError("Reused ABI adapter input changed: " + name)
    if build_record["exit_code"] != 0 or primitive["exit_code"] != 0 or raw["build"]["exit_code"] != 0 or raw["run"]["exit_code"] != 0:
        raise RuntimeError("Successful build and normal primitive evidence are required")
    lengths = [int(value) for value in re.findall(r"sign \d+ rc=0 length=(\d+)", raw["run"]["stdout"])]
    if len(lengths) != 8 or len(re.findall(r"verify \d+ rc=0", raw["run"]["stdout"])) != 8 or max(lengths) > row["sizes"]["signature_bytes_max"]:
        raise RuntimeError("Eight bounded raw signing/verifying rounds are required")
    historical_asan = PILOT / "logs/aigis-sig-before-boundary-fix-asan.log"
    unused_patch = LEGACY / "patches/aigis-sig-i-local-fix1.patch"
    row.update(
        claimed_security_bits=128,
        claimed_quantum_security_bits=80,
        nist_level=None,
        oqs_level=1,
        security_level_basis="claim_floor_mapping",
        security_level_mapping_note=(
            "Provider level 1 maps the official scheme's classical claim of at least 128 bits to an engineering floor; "
            "this is neither a NIST classification nor a security guarantee for this defective implementation."
        ),
        security_claim_evidence=[
            {
                "archive_member": "Algorithm specifications.pdf",
                "sha256": specification_hash,
                "pdf_page": 17,
                "location": "Section 4, Concrete Parameters, printed page 14",
                "quote": "targeted ≥128/256/512 classical (and ≥80/128/256 quantum) bits security",
                "meaning": "PARAMS I is the first of three parameter sets; this records a scheme-design claim, not implementation validation.",
            },
            {
                "archive_member": "Algorithm specifications.pdf",
                "sha256": specification_hash,
                "pdf_page": 18,
                "location": "Table 2, PARAMS I, printed page 15",
                "quote": "PARAMS I 6.41 928 2015 134/117 133/117 144/133 139/122 (129/113)",
                "meaning": "The stated public-key and signature bound match the compiled descriptor: 928 and 2015 bytes.",
            },
        ],
        hash_selection_evidence={
            "archive_member": "Algorithm specifications.pdf",
            "sha256": specification_hash,
            "pdf_page": 22,
            "location": "Table 3, PARAMS I, printed page 19",
            "meaning": "SHAKE128, SHAKE256 and SHA3-256; the compiler selects the official USE_SHA3 branch and excludes ICCS sources.",
        },
        euf_cma=False,
        euf_cma_note="False means no EUF-CMA guarantee is asserted for this preserved, known-defective implementation; normal round trips are not a security proof.",
        primitive_validation_scope=(
            "Normal functional and ABI-negative checks only: three harness messages plus eight independent raw keypair/sign/verify rounds. "
            "Does not establish ASan cleanliness, memory safety, official KAT conformance, constant-time behavior, or security repair."
        ),
        upstream_known_issues=[
            {
                "code": "challenge_sign_bits_reset",
                "archive_member": REFERENCE + "/polyvec.c",
                "source_sha256": build_record["source_sha256"]["polyvec.c"],
                "location": "unpack_c, line 99",
                "summary": "Official PARAM_C <= 64 branch assigns signs = 0 after the first sampled sign. This exact behavior is preserved.",
                "status": "preserved_unmodified",
            },
            {
                "code": "gamma1_post_loop_out_of_bounds_write",
                "archive_member": REFERENCE + "/polyvec.c",
                "source_sha256": build_record["source_sha256"]["polyvec.c"],
                "location": "polyvecl_uniform_gamma1, line 214",
                "summary": "An extra polyz_unpack after the loop writes v->vec[PARAM_L]. Normal successful runs do not establish memory safety.",
                "historical_evidence": historical_asan.relative_to(PILOT).as_posix(),
                "historical_evidence_sha256": digest(historical_asan),
                "historical_evidence_scope": "Earlier pilot ASan run of the same unchanged overflow line; this current module was not re-run with ASan.",
                "status": "preserved_unmodified",
            },
            {
                "code": "verify_early_return_leaks",
                "archive_member": REFERENCE + "/sign.c",
                "source_sha256": build_record["source_sha256"]["sign.c"],
                "location": "msig_verf, challenge mismatch and final norm check",
                "summary": "Two early failure returns after malloc bypass free(buf). The original source is preserved.",
                "status": "preserved_unmodified",
            },
        ],
        algorithm_modified=False,
        patches=[],
        patch_provenance={
            "applied": [],
            "excluded_legacy_patch": unused_patch.relative_to(PILOT).as_posix(),
            "excluded_legacy_patch_sha256": digest(unused_patch),
            "reason": "local-fix1 changes challenge output and repairs upstream defects; it is unnecessary for the observed normal round trips and is not applied.",
        },
        original_source_sha256=build_record["source_sha256"],
        compiled_official_c_sources=SOURCES,
        adapter_sha256=digest(build / "adapter.c"),
        adapter_provenance={
            "reused_inputs": {"adapters/aigis/" + name: sha for name, sha in ADAPTER_INPUT_HASHES.items()},
            "changes": "Only descriptor algorithm/implementation strings and exported getter name changed in the ABI wrapper; official C/H bytes are identical to the ZIP.",
            "external_adaptation": "OS randombytes bridge, output capacities, signature actual length, and pre-validation of hint encoding in the existing ABI wrapper.",
        },
        raw_validation={"keypairs": 8, "signatures_verified": 8, "signature_lengths": lengths, "exit_code": 0},
        raw_evidence=(evidence / "original-raw.json").relative_to(PILOT).as_posix(),
        evidence_sha256={path.name: digest(path) for path in sorted(evidence.glob("original-*.json"))},
        build_recipe="adapters/aigis_reference_sig/build.py",
        evp_status="not_run",
        tls_status="not_run",
        tls_name="ngcc_aigis_sig_plus_i_sha3",
        code_point="0xFE81",
        blocked_reason=None,
    )
    write(HERE / "result.json", [row])
    print(json.dumps({"result_sha256": digest(HERE / "result.json"), "module_sha256": row["module_sha256"], "primitive_status": row["primitive_status"]}))


if __name__ == "__main__":
    finalize()
