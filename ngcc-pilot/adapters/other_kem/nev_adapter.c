#include "ngcc_adapter.h"
#include "api.h"
#include "cca.h"
#include "os_random.h"
#include <setjmp.h>
#include <stdlib.h>
#include <string.h>

/* The original randombytes API is void. The selected upstream KEM uses only
 * stack storage around its randombytes calls, so an entropy failure can unwind
 * to the adapter without leaking an upstream allocation or publishing a key.
 * Each thread has its own failure boundary; no KAT RNG is linked. */
static _Thread_local jmp_buf entropy_failure;
static _Thread_local int entropy_guard_active;

void randombytes(unsigned char *out, unsigned long long length) {
    if (length <= SIZE_MAX && ngcc_os_random(out, (size_t)length) == 0) return;
    if (entropy_guard_active) longjmp(entropy_failure, 1);
    abort(); /* Unreachable through the exported ABI; fail closed if misused. */
}

static int nev_keypair(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap) {
    if (pk == NULL || sk == NULL) return NGCC_ERR_INVALID;
    if (pk_cap < KEM_PUBLICKEYBYTES || sk_cap < KEM_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
    if (setjmp(entropy_failure) != 0) {
        entropy_guard_active = 0;
        ngcc_other_secure_zero(pk, KEM_PUBLICKEYBYTES);
        ngcc_other_secure_zero(sk, KEM_SECRETKEYBYTES);
        return NGCC_ERR_INTERNAL;
    }
    entropy_guard_active = 1;
    int rc = kem_cca_keygen(pk, sk);
    entropy_guard_active = 0;
    return rc == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
}

static int nev_encaps(uint8_t *ct, size_t ct_cap, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pk_len) {
    if (ct == NULL || ss == NULL || pk == NULL || pk_len != KEM_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
    if (ct_cap < KEM_CIPHERTEXTBYTES || ss_cap < KEM_BYTES) return NGCC_ERR_BUFFER;
    if (setjmp(entropy_failure) != 0) {
        entropy_guard_active = 0;
        ngcc_other_secure_zero(ct, KEM_CIPHERTEXTBYTES);
        ngcc_other_secure_zero(ss, KEM_BYTES);
        return NGCC_ERR_INTERNAL;
    }
    entropy_guard_active = 1;
    int rc = kem_cca_enc(ss, ct, pk); /* Original API orders ss before ct. */
    entropy_guard_active = 0;
    return rc == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
}

static int nev_decaps(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t ct_len, const uint8_t *sk, size_t sk_len) {
    uint8_t mutable_ct[KEM_CIPHERTEXTBYTES];
    uint8_t mutable_sk[KEM_SECRETKEYBYTES];
    if (ss == NULL || ct == NULL || sk == NULL || ct_len != KEM_CIPHERTEXTBYTES || sk_len != KEM_SECRETKEYBYTES) return NGCC_ERR_INVALID;
    if (ss_cap < KEM_BYTES) return NGCC_ERR_BUFFER;
    memcpy(mutable_ct, ct, sizeof(mutable_ct));
    memcpy(mutable_sk, sk, sizeof(mutable_sk));
    int rc = kem_cca_dec(ss, mutable_ct, mutable_sk);
    ngcc_other_secure_zero(mutable_sk, sizeof(mutable_sk));
    /* The submitted NEV-C1 code explicitly rejects and leaves ss untouched.
     * Preserve that return/failure behavior; do not invent implicit rejection. */
    return rc == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}

static const ngcc_algorithm_v1 algorithm = {
    .abi_version = NGCC_ABI_VERSION,
    .kind = NGCC_KIND_KEM,
    .algorithm_id = "NEV",
    .parameter_id = "NEV-C1",
    .implementation_id = "Reference-SHA3",
    .public_key_bytes = KEM_PUBLICKEYBYTES,
    .secret_key_bytes = KEM_SECRETKEYBYTES,
    .signature_bytes_max = 0,
    .ciphertext_bytes = KEM_CIPHERTEXTBYTES,
    .shared_secret_bytes = KEM_BYTES,
    .keypair = nev_keypair,
    .sign = NULL,
    .verify = NULL,
    .encaps = nev_encaps,
    .decaps = nev_decaps
};

NGCC_EXPORT const ngcc_algorithm_v1 *ngcc_nev_get_v1(void) { return &algorithm; }
