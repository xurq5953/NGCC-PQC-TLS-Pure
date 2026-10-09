# PQMagic Aigis-sig adapter

This adapter exposes the frozen independent PQMagic Aigis-sig source through
the native ABI. The source is `.runtime/upstream/pqmagic` at commit
`b9ea5ce134966b8f90d637bab97178a92ae130f3` (Apache-2.0). The selected build is
MODE2 with the upstream default SM3 backend and the `std` implementation.

The public, private, and detached signature encodings are the unmodified raw
upstream byte strings. The locked sizes are 1312, 3376, and 2445 bytes. The
adapter identifies this registration as `aigis-sig / mode2-sm3 / pqmagic-ref`
and uses `pqmagic-aigis-sig2-sm3-raw` for each key and signature format.

Signing and verification call the upstream detached API with an empty context.
That API forms its internal message as `00 00 || original_message`; the
isolated functional test checks signatures through both the upstream API and
the upstream internal verifier over those exact bytes. The adapter also
requires the fixed 2445-byte signature length because the frozen upstream
verifier accepts longer inputs and only checks a lower bound.

`runtime_shim.c` supplies `randombytes` with OpenSSL `RAND_bytes`. It routes RNG
and allocation failures through the native exit-4 handler. Upstream heap
allocations use a max-aligned checked wrapper that guards size overflow and
wipes the allocation before release. The adapter does not change upstream
algorithm code or hash selection.

The frozen checkout contains only the `std` Aigis-sig implementation; no
Aigis-sig AVX2 source was found. The isolated target uses generic x86-64 flags
with compiler vectorization disabled. This is implementation selection
metadata, not a performance or constant-time proof.
