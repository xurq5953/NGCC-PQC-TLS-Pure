#include "ngcc_adapter.h"
#include <string.h>

int ngcc_os_random(uint8_t *out, size_t length);
void ngcc_rng_reset(void);
int ngcc_rng_failed(void);

#if defined(NGCC_FROST)
#include "api_frost128.h"
#define crypto_kem_keypair crypto_kem_keypair_Frost128
#define crypto_kem_enc crypto_kem_enc_Frost128
#define crypto_kem_dec crypto_kem_dec_Frost128
#elif defined(NGCC_FLIT)
#include "kem.h"
#define CRYPTO_PUBLICKEYBYTES KEM_PUBLICKEYBYTES
#define CRYPTO_SECRETKEYBYTES KEM_SECRETKEYBYTES
#define CRYPTO_CIPHERTEXTBYTES KEM_CIPHERTEXTBYTES
#define CRYPTO_BYTES SEEDBYTES
#elif defined(NGCC_SCLOUD)
#include "kem.h"
#define CRYPTO_PUBLICKEYBYTES scloudplus_pk
#define CRYPTO_SECRETKEYBYTES scloudplus_kem_sk
#define CRYPTO_CIPHERTEXTBYTES scloudplus_ctx
#define CRYPTO_BYTES scloudplus_ss
#define crypto_kem_keypair scloud_kemkeygen
static int crypto_kem_enc(uint8_t *ct, uint8_t *ss, const uint8_t *pk) { return scloud_kemencaps(pk, ct, ss); }
static int crypto_kem_dec(uint8_t *ss, const uint8_t *ct, const uint8_t *sk) { return scloud_kemdecaps(sk, ct, ss); }
#elif defined(NGCC_DKEM)
#include "dkecca.h"
#define CRYPTO_PUBLICKEYBYTES DKE_PKBYTES
#define CRYPTO_SECRETKEYBYTES DKE_SKBYTES
#define CRYPTO_CIPHERTEXTBYTES DKE_CTBYTES
#define CRYPTO_BYTES DKE_SSBYTES
static int crypto_kem_keypair(uint8_t *pk, uint8_t *sk) {
    uint8_t coins[DKE_SEEDBYTES + DKE_SSBYTES];
    if (ngcc_os_random(coins, sizeof(coins))) return -1;
    DKE_CCA_keygen_derand(pk, sk, coins);
    memset(coins, 0, sizeof(coins));
    return 0;
}
static int crypto_kem_enc(uint8_t *ct, uint8_t *ss, const uint8_t *pk) {
    uint8_t coins[DKE_SEEDBYTES];
    if (ngcc_os_random(coins, sizeof(coins))) return -1;
    DKE_CCA_enc_derand(ct, ss, pk, coins);
    memset(coins, 0, sizeof(coins));
    return 0;
}
static int crypto_kem_dec(uint8_t *ss, const uint8_t *ct, const uint8_t *sk) { DKE_CCA_dec(ss, sk, ct); return 0; }
#elif defined(NGCC_QCTM)
#include "qctm128_kem_api.h"
#define crypto_kem_keypair KEM_KeyGen
#define crypto_kem_enc KEM_Encaps
#define crypto_kem_dec KEM_Decaps
#else
#include "api.h"
#ifdef NGCC_WEAVER
#include "kem.h"
#endif
#endif

static int keypair(uint8_t *pk, size_t pc, uint8_t *sk, size_t sc) {
    if (pc < CRYPTO_PUBLICKEYBYTES || sc < CRYPTO_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
    if (!pk || !sk) return NGCC_ERR_INVALID;
    ngcc_rng_reset();
    if (crypto_kem_keypair(pk, sk) || ngcc_rng_failed()) {
        memset(pk, 0, CRYPTO_PUBLICKEYBYTES);
        memset(sk, 0, CRYPTO_SECRETKEYBYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}
static int encaps(uint8_t *ct, size_t cc, uint8_t *ss, size_t sc, const uint8_t *pk, size_t pl) {
    if (cc < CRYPTO_CIPHERTEXTBYTES || sc < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (!ct || !ss || !pk || pl != CRYPTO_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
    ngcc_rng_reset();
    if (crypto_kem_enc(ct, ss, pk) || ngcc_rng_failed()) {
        memset(ct, 0, CRYPTO_CIPHERTEXTBYTES);
        memset(ss, 0, CRYPTO_BYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}
static int decaps(uint8_t *ss, size_t sc, const uint8_t *ct, size_t cl, const uint8_t *sk, size_t sl) {
    if (sc < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (!ss || !ct || !sk || cl != CRYPTO_CIPHERTEXTBYTES || sl != CRYPTO_SECRETKEYBYTES) return NGCC_ERR_INVALID;
    return crypto_kem_dec(ss, ct, sk) == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}
static const ngcc_algorithm_v1 descriptor = {
    NGCC_ABI_VERSION, NGCC_KIND_KEM, NGCC_ALGORITHM, NGCC_PARAMETER, NGCC_IMPLEMENTATION,
    CRYPTO_PUBLICKEYBYTES, CRYPTO_SECRETKEYBYTES, 0, CRYPTO_CIPHERTEXTBYTES, CRYPTO_BYTES,
    keypair, NULL, NULL, encaps, decaps
};
NGCC_EXPORT const ngcc_algorithm_v1 *NGCC_GETTER(void) { return &descriptor; }
