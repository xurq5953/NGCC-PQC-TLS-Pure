#include "ngcc_adapter.h"
#include "api.h"
#include "kem.h"
#include <errno.h>
#include <string.h>
#include "../../../native/compat/random.h"

/* get_seeds consumes exactly two seed_t values. Supply OS entropy before
 * entering upstream, whose randombytes return value is intentionally ignored. */
static _Thread_local unsigned char entropy[2 * sizeof(seed_t)];
static _Thread_local size_t remaining;
static _Thread_local int random_failed;
static int prepare_entropy(void) {
    size_t done = 0;
    remaining = 0;
    random_failed = 0;
    while (done < sizeof(entropy)) {
        ssize_t n = getrandom(entropy + done, sizeof(entropy) - done, 0);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) { memset(entropy, 0, sizeof(entropy)); return NGCC_ERR_INTERNAL; }
        done += (size_t)n;
    }
    remaining = sizeof(entropy);
    return NGCC_OK;
}
int randombytes(unsigned char *out, unsigned long long len) {
    if (len > remaining) { random_failed = 1; memset(out, 0, (size_t)len); return -1; }
    memcpy(out, entropy + sizeof(entropy) - remaining, (size_t)len);
    remaining -= (size_t)len;
    return 0;
}
static int result(int rc) {
    memset(entropy, 0, sizeof(entropy));
    remaining = 0;
    return random_failed ? NGCC_ERR_INTERNAL : rc == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}
static int keypair(uint8_t *pk, size_t pc, uint8_t *sk, size_t sc) {
    if (!pk || !sk) return NGCC_ERR_INVALID;
    if (pc < CRYPTO_PUBLICKEYBYTES || sc < CRYPTO_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
    if (prepare_entropy() != 0) return NGCC_ERR_INTERNAL;
    return result(crypto_kem_keypair(pk, sk));
}
static int encaps(uint8_t *ct, size_t cc, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pl) {
    if (!ct || !ss || !pk || pl != CRYPTO_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
    if (cc < CRYPTO_CIPHERTEXTBYTES || ss_cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (prepare_entropy() != 0) return NGCC_ERR_INTERNAL;
    return result(crypto_kem_enc(ct, ss, pk));
}
static int decaps(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t cl, const uint8_t *sk, size_t sl) {
    if (!ss || !ct || !sk || cl != CRYPTO_CIPHERTEXTBYTES || sl != CRYPTO_SECRETKEYBYTES) return NGCC_ERR_INVALID;
    if (ss_cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    return crypto_kem_dec(ss, ct, sk) == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}
NGCC_EXPORT const ngcc_algorithm_v1 *ngcc_bike_mlthre_128_sha3_get_v1(void) {
    static const ngcc_algorithm_v1 a = {
        NGCC_ABI_VERSION, NGCC_KIND_KEM, "BIKE-MLThre", "128-sha3", "official-3a5d97532003-optimized-sha3",
        CRYPTO_PUBLICKEYBYTES, CRYPTO_SECRETKEYBYTES, 0, CRYPTO_CIPHERTEXTBYTES, CRYPTO_BYTES,
        keypair, NULL, NULL, encaps, decaps
    };
    return &a;
}
