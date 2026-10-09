# ML-DSA-65 liboqs adapter

This adapter binds the P03 native ABI triple `ml-dsa:65:liboqs-auto` to the
P01-pinned liboqs 0.16.0 `OQS_SIG_alg_ml_dsa_65` API. The pinned installed
header declares 1952-byte public keys, 4032-byte secret keys and a 3309-byte
signature. Initialization checks those runtime `OQS_SIG` lengths against the
frozen values before the algorithm can be used.

Keys and signatures use `liboqs-raw`: the exact byte strings returned or
consumed by liboqs, with no DER, wrapper, digest substitution or padding. The
adapter signs the complete supplied message using
`OQS_SIG_sign_with_ctx_str(..., NULL, 0, ...)` and verifies with the matching
empty-context API. `compute_ns` surrounds only the OQS signature call; key
initialization, imports, allocations and file work remain outside that timer.
Verification length errors and cryptographic rejects are successful data
results (`PQ_OK`, `valid=0`); wrong key kind/encoded length is `PQ_BAD_KEY`.

The frozen liboqs build uses `OQS_USE_OPENSSL` and project-local OpenSSL. Its
public RNG callback returns `void`, and upstream's OpenSSL callback terminates
the process with exit 1 on `RAND_bytes` failure. This adapter installs a
process-local callback that uses the same OpenSSL CSPRNG but routes failure to
the runner's non-returning `pq_rng_failure()` handler, which owns the exit-4
error result. The registered runner is single-operation and single-threaded;
the liboqs RNG callback is process-global. The callback never substitutes
deterministic bytes or continues after a CSPRNG error.

`tests/native/core/liboqs/run.sh` builds the adapter self-test against only the
locked P01 prefix. It covers real keygen/sign/verify, batch calls, rejection
cases, exact size bounds and isolated RNG-failure handling.
