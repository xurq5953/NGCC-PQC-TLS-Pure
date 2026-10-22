#include "ngcc_adapter.h"
#include <stdlib.h>
#include <string.h>

#if defined(NIST_MLDSA)
#include "sign.h"
#elif defined(NIST_MLKEM)
#include "kem.h"
#elif defined(NIST_FALCON)
#include "falcon.h"
#define CRYPTO_PUBLICKEYBYTES FALCON_PUBKEY_SIZE(NIST_LOGN)
#define CRYPTO_SECRETKEYBYTES FALCON_PRIVKEY_SIZE(NIST_LOGN)
#define CRYPTO_BYTES FALCON_SIG_COMPRESSED_MAXSIZE(NIST_LOGN)
#else
#include "api.h"
#endif

#if defined(NIST_MLKEM)
#define CRYPTO_PUBLICKEYBYTES KYBER_PUBLICKEYBYTES
#define CRYPTO_SECRETKEYBYTES KYBER_SECRETKEYBYTES
#define CRYPTO_CIPHERTEXTBYTES KYBER_CIPHERTEXTBYTES
#define CRYPTO_BYTES KYBER_SSBYTES
#endif

static int keypair(uint8_t *pk, size_t pc, uint8_t *sk, size_t sc) {
    if (!pk || !sk || pc < CRYPTO_PUBLICKEYBYTES || sc < CRYPTO_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
#if defined(NIST_FALCON)
    shake256_context rng;
    uint8_t tmp[FALCON_TMPSIZE_KEYGEN(NIST_LOGN)];
    if (shake256_init_prng_from_system(&rng) != 0) return NGCC_ERR_INTERNAL;
    return falcon_keygen_make(&rng, NIST_LOGN, sk, sc, pk, pc, tmp, sizeof(tmp));
#elif defined(NIST_KEM)
    return crypto_kem_keypair(pk, sk);
#else
    return crypto_sign_keypair(pk, sk);
#endif
}

#if defined(NIST_KEM)
static int encaps(uint8_t *ct, size_t cc, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pk_len) {
    if (!ct || !ss || !pk || cc < CRYPTO_CIPHERTEXTBYTES || ss_cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (pk_len != CRYPTO_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
    return crypto_kem_enc(ct, ss, pk);
}

static int decaps(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t ct_len, const uint8_t *sk, size_t sk_len) {
    if (!ss || !ct || !sk || ss_cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (ct_len != CRYPTO_CIPHERTEXTBYTES || sk_len != CRYPTO_SECRETKEYBYTES) return NGCC_ERR_INVALID;
    return crypto_kem_dec(ss, ct, sk);
}
#else
static int sign_message(uint8_t *sig, size_t cap, size_t *len, const uint8_t *msg, size_t n, const uint8_t *sk, size_t sk_len) {
    if (!sig || !len || !sk || (!msg && n) || cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (sk_len != CRYPTO_SECRETKEYBYTES) return NGCC_ERR_INVALID;
#if defined(NIST_MLDSA)
    return crypto_sign_signature(sig, len, msg, n, NULL, 0, sk);
#elif defined(NIST_SLHDSA)
    /* FIPS 205 external pure-sign interface: 0x00 || ctx_len || ctx || M.
     * TLS CertificateVerify uses an empty application context. The original
     * SPHINCS+ reference implementation supplies slh_sign_internal unchanged. */
    if (n > SIZE_MAX - 2) return NGCC_ERR_INVALID;
    uint8_t *m = malloc(n + 2);
    if (!m) return NGCC_ERR_INTERNAL;
    m[0] = 0; m[1] = 0;
    if (n) memcpy(m + 2, msg, n);
    int rc = crypto_sign_signature(sig, len, m, n + 2, sk);
    free(m);
    return rc;
#elif defined(NIST_FALCON)
    shake256_context rng;
    uint8_t tmp[FALCON_TMPSIZE_SIGNDYN(NIST_LOGN)];
    if (shake256_init_prng_from_system(&rng) != 0) return NGCC_ERR_INTERNAL;
    *len = cap;
    return falcon_sign_dyn(&rng, sig, len, FALCON_SIG_COMPRESSED, sk, sk_len, msg, n, tmp, sizeof(tmp));
#else
#error Unknown signature adapter
#endif
}

static int verify_message(const uint8_t *sig, size_t len, const uint8_t *msg, size_t n, const uint8_t *pk, size_t pk_len) {
    if (!sig || !pk || (!msg && n) || len > CRYPTO_BYTES || pk_len != CRYPTO_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
#if defined(NIST_MLDSA)
    return crypto_sign_verify(sig, len, msg, n, NULL, 0, pk);
#elif defined(NIST_SLHDSA)
    if (n > SIZE_MAX - 2) return NGCC_ERR_INVALID;
    uint8_t *m = malloc(n + 2);
    if (!m) return NGCC_ERR_INTERNAL;
    m[0] = 0; m[1] = 0;
    if (n) memcpy(m + 2, msg, n);
    int rc = crypto_sign_verify(sig, len, m, n + 2, pk);
    free(m);
    return rc;
#elif defined(NIST_FALCON)
    uint8_t tmp[FALCON_TMPSIZE_VERIFY(NIST_LOGN)];
    return falcon_verify(sig, len, FALCON_SIG_COMPRESSED, pk, pk_len, msg, n, tmp, sizeof(tmp));
#endif
}
#endif

static const ngcc_algorithm_v1 descriptor = {
    .abi_version = NGCC_ABI_VERSION,
    .algorithm_id = NIST_FAMILY,
    .parameter_id = NIST_PARAMETER,
    .implementation_id = NIST_IMPLEMENTATION,
    .public_key_bytes = CRYPTO_PUBLICKEYBYTES,
    .secret_key_bytes = CRYPTO_SECRETKEYBYTES,
    .keypair = keypair,
#if defined(NIST_KEM)
    .kind = NGCC_KIND_KEM,
    .ciphertext_bytes = CRYPTO_CIPHERTEXTBYTES,
    .shared_secret_bytes = CRYPTO_BYTES,
    .encaps = encaps,
    .decaps = decaps,
#else
    .kind = NGCC_KIND_SIGNATURE,
    .signature_bytes_max = CRYPTO_BYTES,
    .sign = sign_message,
    .verify = verify_message,
#endif
};

NGCC_EXPORT const ngcc_algorithm_v1 *NIST_GETTER(void) { return &descriptor; }
