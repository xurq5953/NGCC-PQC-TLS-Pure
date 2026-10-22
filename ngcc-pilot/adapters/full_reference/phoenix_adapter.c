#include "ngcc_adapter.h"
#include "api.h"
#include <string.h>

void ngcc_rng_reset(void);
int ngcc_rng_failed(void);
static int keypair(uint8_t *pk, size_t pc, uint8_t *sk, size_t sc) {
    if (pc < CRYPTO_PUBLICKEYBYTES || sc < CRYPTO_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
    if (!pk || !sk) return NGCC_ERR_INVALID;
    ngcc_rng_reset();
    if (crypto_sign_keypair(pk, sk) || ngcc_rng_failed()) {
        memset(pk, 0, CRYPTO_PUBLICKEYBYTES);
        memset(sk, 0, CRYPTO_SECRETKEYBYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}
static int sign_message(uint8_t *sig, size_t cap, size_t *len, const uint8_t *msg, size_t mlen, const uint8_t *sk, size_t sl) {
    if (len) *len = 0;
    if (cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (!sig || !len || !sk || sl != CRYPTO_SECRETKEYBYTES || (!msg && mlen)) return NGCC_ERR_INVALID;
    static const uint8_t empty = 0;
    if (!msg) msg = &empty;
    ngcc_rng_reset();
    size_t internal_length = 0;
    int rc = crypto_sign_signature(sig, len, &internal_length, msg, mlen, sk);
    if (rc || ngcc_rng_failed() || !*len || *len > CRYPTO_BYTES) {
        memset(sig, 0, CRYPTO_BYTES);
        *len = 0;
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}
static int verify_message(const uint8_t *sig, size_t len, const uint8_t *msg, size_t mlen, const uint8_t *pk, size_t pl) {
    if (!sig || !pk || pl != CRYPTO_PUBLICKEYBYTES || !len || len > CRYPTO_BYTES || (!msg && mlen)) return NGCC_ERR_INVALID;
    static const uint8_t empty = 0;
    if (!msg) msg = &empty;
    return crypto_sign_verify(sig, len, msg, mlen, pk) == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}
static const ngcc_algorithm_v1 descriptor = {
    NGCC_ABI_VERSION, NGCC_KIND_SIGNATURE, NGCC_ALGORITHM, NGCC_PARAMETER, NGCC_IMPLEMENTATION,
    CRYPTO_PUBLICKEYBYTES, CRYPTO_SECRETKEYBYTES, CRYPTO_BYTES, 0, 0,
    keypair, sign_message, verify_message, NULL, NULL
};
NGCC_EXPORT const ngcc_algorithm_v1 *NGCC_GETTER(void) { return &descriptor; }
