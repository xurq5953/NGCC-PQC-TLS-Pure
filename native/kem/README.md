# ML-KEM-768 adapter

This adapter implements the frozen `pq_kem_adapter` ABI with the direct
ML-KEM-768 API from the repository's locked liboqs installation. It is a KEM
capability for round-trip testing and must not be registered as a payment
signature algorithm.

The frozen liboqs header defines the raw sizes as public key 1184 bytes, secret
key 2400 bytes, ciphertext 1088 bytes, and shared secret 32 bytes. `liboqs-raw`
is used for each byte format. The metadata-only `pq_adapter` descriptor stores
ciphertext format/size in its legacy `signature_format`/`signature_capacity`
slots; its signature callbacks are null so it cannot be used to sign or verify.

The adapter copies imported keys into owned memory and wipes private key copies,
generated private keys, temporary shared secrets on failure, and caller output
buffers when an operation fails. It measures only the direct `encaps` or
`decaps` call; initialization, key import, allocation, and key generation are
outside those measurements. Shared secrets remain in caller memory and are
never logged or serialized by this adapter.

The custom liboqs RNG callback fills entropy through the frozen OpenSSL
`RAND_bytes` API. Because liboqs's callback has no error return, a failed
`RAND_bytes` call wipes the requested output and invokes `pq_rng_failure()`;
the registered runner handler publishes its internal error and exits 4. No
deterministic seed or test-only randomness is installed in this adapter.

Ciphertext length is checked before entering liboqs. A fixed-length ciphertext
with changed bits is passed to the real decapsulation routine. ML-KEM's
implicit-rejection behavior may return `OQS_SUCCESS` and a pseudorandom
rejection secret; callers must not interpret that status as ciphertext
validity. The functional test compares such secrets only in memory against the
encapsulation secret and emits only boolean outcomes and aggregate counts.

The frozen public header exposes `OQS_KEM_ml_kem_768_keypair`, `encaps`, and
`decaps`, but no public-key extraction function for a raw private key. In the
locked upstream source, the ML-KEM-768 reference implementation copies the
public key into the secret-key encoding at
`sk + MLKEM_INDCPA_SECRETKEYBYTES` (`src/kem/ml_kem/mlkem-native_ml-kem-768_ref/mlkem/src/kem.c`,
line 223) and reads it back at the same offset for decapsulation (line 383).
For this parameter set that prefix is 1152 bytes. This is an upstream encoding
detail, not a public liboqs extraction API; this adapter does not add a new ABI
for it. Key generation returns the public and private encodings separately.

The locked liboqs installation was built with `OQS_DIST_BUILD=ON` and
`OQS_USE_OPENSSL=ON`. The adapter identifies the implementation as
`liboqs-auto`; it does not claim that AVX2 was selected or measured.

Run `tests/native/expansion/kem/run.sh` from WSL after the main Agent's unified
native build barrier. The standalone functional test performs 64 real
keygen/encaps/decaps round trips, wrong-key and bit-flipped-ciphertext implicit
rejection checks, malformed-length and output-capacity checks, zeroed-output
checks, and an injected RNG failure check. Its JSON summary contains assertion,
skip, and call counts only; it does not contain key or shared-secret bytes.
