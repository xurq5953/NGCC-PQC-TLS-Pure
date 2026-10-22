#include "ngcc_adapter.h"
#include "nss_hqc_core.h"
#include "drng.h"
#include "os_random.h"
#include <pthread.h>

/* Runtime entropy boundary for the unmodified core. drng.c and KAT mains
 * are not linked; this placeholder object is never read or written. */
DRNG_ctx drng_algorithm;
int get_random_number(DRNG_ctx *unused, unsigned char *out, unsigned long long bit_length) {
    (void)unused;
    if ((bit_length & 7u) != 0 || bit_length / 8u > SIZE_MAX) return -1;
    return ngcc_os_random(out, (size_t)(bit_length / 8u));
}

/* The upstream GF lookup tables initialize lazily without synchronization.
 * Serialize this reference adapter to preserve correctness with concurrent
 * callers, without patching algorithm sources. */
static pthread_mutex_t operation_lock = PTHREAD_MUTEX_INITIALIZER;

static int nss_keypair(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap) {
    unsigned long long pk_len = 0, sk_len = 0;
    if (pk == NULL || sk == NULL) return NGCC_ERR_INVALID;
    if (pk_cap < NSS_HQC_PK_BYTES || sk_cap < NSS_HQC_SK_BYTES) return NGCC_ERR_BUFFER;
    if (pthread_mutex_lock(&operation_lock) != 0) return NGCC_ERR_INTERNAL;
    int rc = nss_hqc_keygen(pk, &pk_len, sk, &sk_len);
    pthread_mutex_unlock(&operation_lock);
    if (rc != 0 || pk_len != NSS_HQC_PK_BYTES || sk_len != NSS_HQC_SK_BYTES) {
        ngcc_other_secure_zero(pk, NSS_HQC_PK_BYTES);
        ngcc_other_secure_zero(sk, NSS_HQC_SK_BYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}

static int nss_encaps(uint8_t *ct, size_t ct_cap, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pk_len) {
    unsigned long long ss_len = 0, ct_len = 0;
    if (ct == NULL || ss == NULL || pk == NULL || pk_len != NSS_HQC_PK_BYTES) return NGCC_ERR_INVALID;
    if (ct_cap < NSS_HQC_CT_FULL_BYTES || ss_cap < NSS_HQC_SS_BYTES) return NGCC_ERR_BUFFER;
    if (pthread_mutex_lock(&operation_lock) != 0) return NGCC_ERR_INTERNAL;
    int rc = nss_hqc_enc(pk, pk_len, ss, &ss_len, ct, &ct_len);
    pthread_mutex_unlock(&operation_lock);
    if (rc != 0 || ss_len != NSS_HQC_SS_BYTES || ct_len != NSS_HQC_CT_FULL_BYTES) {
        ngcc_other_secure_zero(ct, NSS_HQC_CT_FULL_BYTES);
        ngcc_other_secure_zero(ss, NSS_HQC_SS_BYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}

static int nss_decaps(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t ct_len, const uint8_t *sk, size_t sk_len) {
    unsigned long long ss_len = 0;
    if (ss == NULL || ct == NULL || sk == NULL || ct_len != NSS_HQC_CT_FULL_BYTES || sk_len != NSS_HQC_SK_BYTES) return NGCC_ERR_INVALID;
    if (ss_cap < NSS_HQC_SS_BYTES) return NGCC_ERR_BUFFER;
    if (pthread_mutex_lock(&operation_lock) != 0) return NGCC_ERR_INTERNAL;
    int rc = nss_hqc_dec(sk, sk_len, ct, ct_len, ss, &ss_len);
    pthread_mutex_unlock(&operation_lock);
    if (ss_len != NSS_HQC_SS_BYTES) return NGCC_ERR_INTERNAL;
    /* Preserve upstream rejection output and error: the submitted code writes
     * a hash-derived rejection secret while returning -1 for bad ciphertext. */
    return rc == 0 ? NGCC_OK : (rc == -1 ? NGCC_ERR_INVALID : NGCC_ERR_INTERNAL);
}

static const ngcc_algorithm_v1 algorithm = {
    .abi_version = NGCC_ABI_VERSION,
    .kind = NGCC_KIND_KEM,
    .algorithm_id = "NSS-HQC",
    .parameter_id = "HQC-128",
    .implementation_id = "Reference",
    .public_key_bytes = NSS_HQC_PK_BYTES,
    .secret_key_bytes = NSS_HQC_SK_BYTES,
    .signature_bytes_max = 0,
    .ciphertext_bytes = NSS_HQC_CT_FULL_BYTES,
    .shared_secret_bytes = NSS_HQC_SS_BYTES,
    .keypair = nss_keypair,
    .sign = NULL,
    .verify = NULL,
    .encaps = nss_encaps,
    .decaps = nss_decaps
};

NGCC_EXPORT const ngcc_algorithm_v1 *ngcc_nss_hqc_get_v1(void) { return &algorithm; }
