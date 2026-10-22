#include "ngcc_adapter.h"
#include "KEM_AlgorithmInstance.h"
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

void ngcc_rng_reset(void);
int ngcc_rng_failed(void);
static ngcc_algorithm_v1 descriptor;
static pthread_once_t once = PTHREAD_ONCE_INIT;

static int keypair(uint8_t *pk, size_t pc, uint8_t *sk, size_t sc) {
    if (pc < descriptor.public_key_bytes || sc < descriptor.secret_key_bytes) return NGCC_ERR_BUFFER;
    if (!pk || !sk) return NGCC_ERR_INVALID;
    unsigned long long pl = 0, sl = 0;
    ngcc_rng_reset();
    int rc = kem_keygen(pk, &pl, sk, &sl);
    if (rc || ngcc_rng_failed() || pl != descriptor.public_key_bytes || sl != descriptor.secret_key_bytes) {
        memset(pk, 0, descriptor.public_key_bytes);
        memset(sk, 0, descriptor.secret_key_bytes);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}
static int adapter_encaps(uint8_t *ct, size_t cc, uint8_t *ss, size_t sc, const uint8_t *pk, size_t pl) {
    if (cc < descriptor.ciphertext_bytes || sc < descriptor.shared_secret_bytes) return NGCC_ERR_BUFFER;
    if (!ct || !ss || !pk || pl != descriptor.public_key_bytes) return NGCC_ERR_INVALID;
    uint8_t *copy = malloc(pl);
    if (!copy) return NGCC_ERR_INTERNAL;
    memcpy(copy, pk, pl);
    unsigned long long cl = 0, sl = 0;
    ngcc_rng_reset();
    int rc = kem_enc(copy, pl, ss, &sl, ct, &cl);
    free(copy);
    if (rc || ngcc_rng_failed() || cl != descriptor.ciphertext_bytes || sl != descriptor.shared_secret_bytes) {
        memset(ct, 0, descriptor.ciphertext_bytes);
        memset(ss, 0, descriptor.shared_secret_bytes);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}
static int adapter_decaps(uint8_t *ss, size_t sc, const uint8_t *ct, size_t cl, const uint8_t *sk, size_t sl) {
    if (sc < descriptor.shared_secret_bytes) return NGCC_ERR_BUFFER;
    if (!ss || !ct || !sk || cl != descriptor.ciphertext_bytes || sl != descriptor.secret_key_bytes || sl > SIZE_MAX - cl) return NGCC_ERR_INVALID;
    uint8_t *copy = malloc(sl + cl);
    if (!copy) return NGCC_ERR_INTERNAL;
    memcpy(copy, sk, sl);
    memcpy(copy + sl, ct, cl);
    unsigned long long length = 0;
    int rc = kem_dec(copy, sl, copy + sl, cl, ss, &length);
    volatile uint8_t *erase = copy;
    for (size_t i = 0; i < sl + cl; i++) erase[i] = 0;
    free(copy);
    return rc == 0 && length == descriptor.shared_secret_bytes ? NGCC_OK : NGCC_ERR_INVALID;
}
static void initialize(void) {
    descriptor = (ngcc_algorithm_v1){
        NGCC_ABI_VERSION, NGCC_KIND_KEM, NGCC_ALGORITHM, NGCC_PARAMETER, NGCC_IMPLEMENTATION,
        kem_get_pk_len_bytes(), kem_get_sk_len_bytes(), 0, kem_get_ct_len_bytes(), kem_get_ss_len_bytes(),
        keypair, NULL, NULL, adapter_encaps, adapter_decaps
    };
}
NGCC_EXPORT const ngcc_algorithm_v1 *NGCC_GETTER(void) {
    pthread_once(&once, initialize);
    return &descriptor;
}
