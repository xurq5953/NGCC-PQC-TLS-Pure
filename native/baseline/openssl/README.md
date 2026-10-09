# OpenSSL ECDSA P-256 adapter

This adapter implements `ecdsa:p256-sha256:openssl-auto` with OpenSSL 3's EVP
API. It receives and signs the exact message bytes supplied by the native
runner; SHA-256 is selected by `EVP_DigestSignInit_ex` and
`EVP_DigestVerifyInit_ex`. ECDSA signatures and keys use DER encodings.

The key formats are SPKI DER (`ecdsa-p256-spki-der`) and PKCS#8 DER
(`ecdsa-p256-pkcs8-der`); signatures use `ecdsa-p256-sha256-der`. Importers
require complete input consumption, the expected EC key type, and the named
`prime256v1` group. Trailing bytes, another curve, and a key in the wrong DER
format are rejected as `PQ_BAD_KEY`.

The ABI capacities are 128 bytes for P-256 SPKI, 256 bytes for P-256 PKCS#8,
and 72 bytes for ECDSA DER signatures. The first two are conservative limits
for these fixed P-256 ASN.1 structures; encoding is measured with OpenSSL's
`i2d_*` length query and rejected if a result exceeds its limit. The signature
bound follows DER's maximum representation of two positive 256-bit integers:
each may require a 33-byte INTEGER value, plus tag/length, and the enclosing
SEQUENCE adds two bytes. Returned key/signature lengths are the encoded lengths,
never the capacities.

The timer encloses only `EVP_Digest*Update` plus `EVP_Digest*Final`; key import,
context allocation/initialization, DER parsing/export, and buffer allocation
are outside the compute interval. A verify result of exactly zero is an
ordinary invalid signature (`PQ_OK`, `valid=0`); any EVP verification result
other than zero or one is an internal failure. Malformed signature DER is
classified before EVP verification and is an ordinary invalid signature.

The test-only build (`PQFIN_TESTING`) exposes a helper that builds a private
HASH-DRBG seeded by OpenSSL TEST-RAND, then reduces the test entropy below the
reseed requirement. The first private-RNG request therefore fails at reseed;
the test confirms that real P-256 key generation propagates this as
`PQ_INTERNAL`. Production builds do not contain this hook or consult an
environment variable for RNG behavior. The test runner compiles and links
against the frozen project-local OpenSSL prefix, checks that runtime linkage
resolves to that prefix, and exercises the P02 ASCII and Chinese golden
payloads plus invalid-key/signature cases.
