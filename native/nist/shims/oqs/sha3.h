#ifndef NIST_REF_SHA3_H
#define NIST_REF_SHA3_H
#include <stdint.h>
#include <string.h>
#include "fips202.h"
/* Only API translation; SHAKE is the official SPHINCS+ C ref, SHA3 the
 * official CRYSTALS C ref. HQC's incremental SHA3 inputs are concatenated. */
typedef struct { uint64_t state[26]; } OQS_SHA3_shake256_inc_ctx;
typedef struct { uint8_t *data; size_t len; } nist_sha3_buffer;
typedef nist_sha3_buffer OQS_SHA3_sha3_256_inc_ctx;
typedef nist_sha3_buffer OQS_SHA3_sha3_512_inc_ctx;
void nist_sha3_init(nist_sha3_buffer *ctx);
void nist_sha3_absorb(nist_sha3_buffer *ctx, const uint8_t *p, size_t n);
void nist_sha3_release(nist_sha3_buffer *ctx);
void pqcrystals_dilithium_fips202_ref_sha3_256(uint8_t *out, const uint8_t *p, size_t n);
void pqcrystals_dilithium_fips202_ref_sha3_512(uint8_t *out, const uint8_t *p, size_t n);
#define OQS_SHA3_shake256_inc_init(c) shake256_inc_init((c)->state)
#define OQS_SHA3_shake256_inc_absorb(c, p, n) shake256_inc_absorb((c)->state, p, n)
#define OQS_SHA3_shake256_inc_finalize(c) shake256_inc_finalize((c)->state)
#define OQS_SHA3_shake256_inc_squeeze(p, n, c) shake256_inc_squeeze(p, n, (c)->state)
#define OQS_SHA3_shake256_inc_ctx_release(c) memset((c), 0, sizeof(*(c)))
#define OQS_SHA3_sha3_256_inc_init(c) nist_sha3_init(c)
#define OQS_SHA3_sha3_256_inc_absorb(c, p, n) nist_sha3_absorb(c, p, n)
#define OQS_SHA3_sha3_256_inc_finalize(p, c) pqcrystals_dilithium_fips202_ref_sha3_256(p, (c)->data, (c)->len)
#define OQS_SHA3_sha3_256_inc_ctx_release(c) nist_sha3_release(c)
#define OQS_SHA3_sha3_512_inc_init(c) nist_sha3_init(c)
#define OQS_SHA3_sha3_512_inc_absorb(c, p, n) nist_sha3_absorb(c, p, n)
#define OQS_SHA3_sha3_512_inc_finalize(p, c) pqcrystals_dilithium_fips202_ref_sha3_512(p, (c)->data, (c)->len)
#define OQS_SHA3_sha3_512_inc_ctx_release(c) nist_sha3_release(c)
#endif
