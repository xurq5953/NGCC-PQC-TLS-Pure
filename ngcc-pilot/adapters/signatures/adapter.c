#include "ngcc_adapter.h"
#include "sign.h"
#include <limits.h>
#include <string.h>

void ngcc_rng_reset(void);
int ngcc_rng_failed(void);

#ifdef NGCC_BIT
#include "params.h"
#define PK_BYTES BIT_PUBLICKEYBYTES
#define SK_BYTES BIT_SECRETKEYBYTES
#define SIG_BYTES BIT_SIGNBYTES
#elif defined(NGCC_DARTS)
#define PK_BYTES CRYPTO_PUBLICKEYBYTES
#define SK_BYTES CRYPTO_SECRETKEYBYTES
#define SIG_BYTES CRYPTO_SIGNATUREBYTES
#else
#define PK_BYTES CRYPTO_PUBLICKEYBYTES
#define SK_BYTES CRYPTO_SECRETKEYBYTES
#define SIG_BYTES CRYPTO_BYTES
#endif

static int keypair(uint8_t *pk, size_t pc, uint8_t *sk, size_t sc) {
    if (pc < PK_BYTES || sc < SK_BYTES) return NGCC_ERR_BUFFER;
    if (!pk || !sk) return NGCC_ERR_INVALID;
    ngcc_rng_reset();
#ifdef NGCC_BIT
    unsigned long long plen = 0, slen = 0;
    int rc = bit_sig_keygen(pk, &plen, sk, &slen);
    if (plen != PK_BYTES || slen != SK_BYTES) rc = -1;
#else
    int rc = crypto_sign_keypair(pk, sk);
#endif
    if (rc || ngcc_rng_failed()) {
        memset(pk, 0, PK_BYTES);
        memset(sk, 0, SK_BYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}

static int sign_message(uint8_t *sig, size_t cap, size_t *len, const uint8_t *msg, size_t mlen, const uint8_t *sk, size_t sklen) {
    if (len) *len = 0;
    if (cap < SIG_BYTES) return NGCC_ERR_BUFFER;
    if (!len || !sig || !sk || (!msg && mlen) || sklen != SK_BYTES || mlen > ULLONG_MAX) return NGCC_ERR_INVALID;
    static const uint8_t empty = 0;
    if (!msg) msg = &empty;
    ngcc_rng_reset();
#ifdef NGCC_BIT
    unsigned long long size = 0;
    int rc = bit_sig_sign((uint8_t *)sk, sklen, msg, mlen, sig, &size);
    *len = (size_t)size;
#elif defined(NGCC_DARTS)
    int rc = crypto_sign_signature(sig, len, msg, mlen, sk);
#else
    int rc = crypto_sign_signature(sig, len, msg, mlen, NULL, 0, sk);
#endif
    if (rc || ngcc_rng_failed() || !*len || *len > SIG_BYTES) {
        memset(sig, 0, SIG_BYTES);
        *len = 0;
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}

static int verify_message(const uint8_t *sig, size_t len, const uint8_t *msg, size_t mlen, const uint8_t *pk, size_t pklen) {
    if (!sig || !pk || (!msg && mlen) || pklen != PK_BYTES || len != SIG_BYTES || mlen > ULLONG_MAX) return NGCC_ERR_INVALID;
    static const uint8_t empty = 0;
    if (!msg) msg = &empty;
#ifdef NGCC_BIT
    int rc = bit_sig_verify(sig, len, msg, mlen, pk, pklen);
#elif defined(NGCC_DARTS)
    int rc = crypto_sign_verify(sig, len, msg, mlen, pk);
#else
    int rc = crypto_sign_verify(sig, len, msg, mlen, NULL, 0, pk);
#endif
    return rc == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}

static const ngcc_algorithm_v1 descriptor = {
    NGCC_ABI_VERSION, NGCC_KIND_SIGNATURE, NGCC_ALGORITHM, NGCC_PARAMETER, NGCC_IMPLEMENTATION,
    PK_BYTES, SK_BYTES, SIG_BYTES, 0, 0, keypair, sign_message, verify_message, NULL, NULL
};
NGCC_EXPORT const ngcc_algorithm_v1 *NGCC_GETTER(void) { return &descriptor; }
