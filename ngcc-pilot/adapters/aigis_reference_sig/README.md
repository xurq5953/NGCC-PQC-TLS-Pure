# Aigis-Sig+ I: original Reference C adapter

This candidate uses the exact official `Aigis-Sig+-I` Reference C source with `PARAMS=1 USE_SHA3`. No algorithm patch is applied. The source archive is pinned to SHA-256 `88242576a3ae8f9d090b0c9045020f04ee9b5ae828e01b839f25267959e9c7ea`; each extracted C/header hash is recorded and compared with the ZIP during finalization. The explicit compilation list excludes ICCS, AVX2, IPP, KAT RNG and assembly implementations. Unused headers extracted from the archive are listed for provenance, but are not compilation inputs unless included by the selected SHA3 sources.

Run from the repository root in WSL:

```sh
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile build
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile claims
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile finalize
.runtime/tools/just --justfile ngcc-pilot/adapters/aigis_reference_sig/Justfile format
```

`build` runs Python through uv, extracts the verified archive, compiles with GCC using scalar x86-64 flags, runs the isolated ABI harness and eight raw signing rounds, then finalizes metadata. `finalize` only checks saved artifacts and evidence and regenerates metadata; it does not rebuild or rerun C. `claims` extracts the official specification and prints the security-claim context. None of these commands restart services or modify the global registry.

The adapter reuses the existing OS RNG bridge and bounded `ngcc_algorithm_v1` wrapper. It changes only the wrapper's descriptor identity and exported getter name. Its hint-encoding checks reject malformed input before the upstream length-less unpacker; well-formed signature bytes are unchanged. The official algorithm source remains byte-identical to its archive. Reused wrapper/RNG hashes are pinned in `build.py`.

The original module passed three harness messages (including empty and TLS CertificateVerify-shaped input), altered-message/signature rejection, truncation and output-capacity checks. Eight independent raw keypair/sign/verify rounds also succeeded. Public key: 928 bytes; secret key: 2800 bytes; signature upper bound: 2015 bytes. Raw signatures were 1991–2008 bytes. The provider must carry the actual signature length, without padding.

The former `local-fix1` patch is **not applied**. Normal functional runs do not require it. The original challenge's `signs = 0`, the post-loop polynomial write, and verifier failure-path leaks are preserved and recorded in `upstream_known_issues`. Historical pilot ASan output identifies the same unchanged out-of-bounds write; no clean ASan result is claimed for this build. `euf_cma: false` means this adapter does not assert an EUF-CMA guarantee for the preserved implementation, not that these functional tests constitute a cryptanalytic proof.

The official specification targets PARAMS I at at least 128 classical and 80 quantum bits. These are scheme-design claims, not guarantees for the known-defective implementation. `nist_level` remains null; `oqs_level=1` is only the existing provider's engineering floor mapping. The candidate preserves this distinction in its evidence.

`result.json` is the handoff record. Its `primitive_status=pass` describes functional tests, and `tls_eligible=true` describes necessary ABI/field-size conditions. EVP and real TLS are separately marked `not_run` here until the integrating runtime performs those checks. The candidate module is `build/original/adapter.so`, exporting only `ngcc_aigis_sig_plus_i_sha3_get_v1`.
