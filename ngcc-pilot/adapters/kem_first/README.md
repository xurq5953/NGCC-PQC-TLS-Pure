# NGCC KEM 1–5 adaptation

The category order is captured in `../../official-kem-list.html`. `sources.json`
locks all five untouched ZIP files by official URL, byte count and SHA-256.
`result.json` is the integration manifest; status is per exact implementation,
not a claim covering every parameter in a submission.

| Submission | Selected inspection path | Result |
|---|---|---|
| Aigis-Enc+ | I Reference SHA3 | Blocked: original invalid-ciphertext path reads before SK and fails to return its fallback; no pilot algorithm fixes applied |
| Amoeba | 576 Reference, optimized also inspected | Blocked: ICCS auxiliary XOF/hash is wired directly into core |
| BAG-Loong | 128 Reference | Blocked: ICCS auxiliary XOF/hash is wired directly into core |
| BAG-Piglet | 128 Reference, optimized also inspected | Blocked: ICCS auxiliary XOF is wired directly into core; `using_shake` FFI names do not implement SHAKE |
| BIKE-MLThre | 128 **Optimized**, SHA3-384 / SHAKE256 | Build and 20 primitive checks passed; EVP/TLS are the integration agent's stages |

No algorithm implementation is repaired or replaced. The four exclusion reasons
are supported by ZIP-contained source paths, hashes, and line excerpts in
`excluded-evidence.json`.

## Rebuild in WSL

From the repository root:

```sh
.runtime/tools/uv run --no-project python ngcc-pilot/adapters/kem_first/build.py
.runtime/tools/uv run --no-project python ngcc-pilot/adapters/kem_first/audit_exclusions.py
```

Dependencies: GCC, CMake, binutils, Linux `getrandom`, libm, OpenSSL development
headers for the upstream CMake discovery. Source ZIPs live in
`ngcc-pilot/downloads/`. `build.py` verifies the SHA-256 lock before extracting
only the chosen BIKE tree, refuses changed extracted files, builds the upstream
`bike` library target, links the ABI adapter, and tests it in a separate process.
The generated `build/` tree is disposable; do not commit native artifacts.

The official `USE_API_PKC_AUX=OFF` switch selects SHA3/SHAKE. Upstream's
`USE_NIST_RAND` switch is used **only** to route `get_seeds` to the external
`randombytes` callback. We do not compile or link its deterministic `rng.c`,
`drng.c`, `auxfunc.c`, or `aux_prf.c`; the build checks its compilation inventory.
The adapter obtains both seed values from Linux `getrandom` before entering the
upstream operation and propagates entropy failure. No KAT seed is used.

The native build uses upstream optimized SIMD dispatch, including upstream
per-file AVX2/AVX512 flags. This is explicitly an Optimized instance and must
not be labelled Reference. Global optimization is `-O3 -march=native` with
hidden symbols; the only exported symbol is the descriptor getter.

BIKE lengths are PK 1541, SK 5223, CT 1573, SS 32 bytes. The adapter preserves
implicit rejection, validates exact inputs and output capacities, and never
truncates the shared secret. Functional tests are not a cryptographic security
review or KAT-equivalence claim. Logs contain commands, exits and metadata,
without private keys or shared secrets.
