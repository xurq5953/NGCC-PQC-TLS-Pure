# TRINE Reference pilot adapter

## Exact selected variant

| Item | Value |
| --- | --- |
| Official archive | `downloads/TRINE.zip` |
| SHA-256 | `4b22f54b07509833b08d32402ffe06d7566e4c87622f9931079e791c80f4765d` |
| Source directory | `upstream/TRINE/Implementations/Reference_Implementation/TRINE-128-balanced` |
| Compile-time parameter | `PARAMS=1` (TRINE Balanced-I, lambda=128) |
| Hash backend | Official normal/speed `USE_SHA3` branch; `hashkdf.c` uses SHAKE256 |
| Algorithm / parameter / implementation IDs | `ngcc-trine` / `balanced-i-sha3` / `reference-sha3` |
| Public key / secret key / detached signature | 16,004 / 32 / 3,156 bytes |
| Library / exported getter | `build/modules/libngcc_trine.so` / `ngcc_trine_get_v1` |

The ICCS KAT target selects `USE_ICCS`, while the official normal/speed target
selects `USE_SHA3`. This pilot follows the latter; its keys and signatures must
not be labelled as an ICCS hash instance or validated against ICCS-backend KAT
vectors. The hash backend is therefore included in the parameter identity.

## Reproduce

From the `ngcc-pilot` directory on x86-64 Linux or WSL:

```sh
python3 adapters/trine/build.py
python3 adapters/trine/smoke.py
```

The direct build needs GCC and standard Linux development headers. It does not
need CMake or OpenSSL: the selected hash implementation is the submitted
`fips202.c`, and the RNG bridge uses Linux `getrandom`. The included
`CMakeLists.txt` also supports the parent build. Compiler flags are recorded in
`logs/trine-build.json`; they include `-O3 -fomit-frame-pointer -march=native
-mno-avx512f -fPIC -fvisibility=hidden`. These flags allow the compiler's normal
auto-vectorization but do not add a hand-written AVX2 implementation or allow
AVX-512. The resulting binary is specific to the build host's CPU features.

## Changes made by the adapter

1. Build from an explicit source list based on upstream `CMakeLists.txt`.
   The supplied Makefile names `meds.o` although the archive contains
   `trine.c`; the adapter selects `trine.c` directly. No upstream source is
   modified. Speed-test programs, CPU-frequency helpers, KAT harnesses and
   their RNGs are omitted.
2. Replace the process-global deterministic test RNG with a `getrandom` bridge
   of the same signature. It handles short reads and EINTR and propagates
   failures through the upstream return path. It never installs fixed seeds.
3. Check all public/secret-key and signature lengths and caller capacities.
   Check both `size_t` and upstream `unsigned long long` addition bounds.
4. `crypto_sign` returns `signature || message`; allocate exactly that
   temporary size, call the original implementation and return only the
   first 3,156 signature bytes. The existing `crypto_sign_verify` already
   consumes a detached signature and is called directly.
5. Hide every upstream symbol. A linker version script exports only
   `ngcc_trine_get_v1`, preventing collisions with other submissions' API,
   hashing and RNG names.

The original implementation's variable-time arithmetic remains unchanged.
This pilot makes no new side-channel claim. The original verification API
uses the same negative return code for invalid signatures and internal
failures, so the adapter maps either to `NGCC_ERR_INVALID`; key generation
and signing errors map to `NGCC_ERR_INTERNAL`.

## Verification and scope

`logs/trine-build.json` records exact compiler arguments, the module checksum,
33 source/header checksums and the dynamic exports. `logs/trine-smoke.json`
records the completed smoke-test checks. These cover empty, 32-byte and
4,096-byte messages, modified messages/signatures, truncated data, insufficient
output capacities and overflowing lengths. Timing fields are only diagnostic
durations from this run and are **not benchmark results**.

This is a build/primitive adapter. No OpenSSL EVP, certificate encoding,
TLS-SIGALG registration or TLS handshake is implemented or tested by this
directory. The 16,004-byte public key needs corresponding SPKI encoding and
certificate handling in the provider; the 3,156-byte detached signature is
the value that the provider must expose to CertificateVerify.

The original ICCS `auxfunc.c` contains the SM3 padding-length issue at 512 MiB.
It is not linked into this SHA3 module, and no message-length cap is used to
hide it. If a future adapter selects the ICCS instance, it must make an
explicit decision about that upstream issue and its version identity.
