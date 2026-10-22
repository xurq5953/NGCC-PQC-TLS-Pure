#include "ngcc_adapter.h"
#include "api.h"
#include "os_random.h"

_Static_assert(PARAMS == 1, "Aigis-Enc+ pilot selects parameter I");
_Static_assert(KEM_PUBLICKEYBYTES == 656, "Unexpected public key size");
_Static_assert(KEM_SECRETKEYBYTES == 1456, "Unexpected secret key size");
_Static_assert(KEM_CIPHERTEXTBYTES == 896, "Unexpected ciphertext size");
_Static_assert(KEM_BYTES == 16, "I uses a 16-byte shared secret, not ML-KEM's 32");

static int enc_keypair(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap) {
    if (!pk || !sk) return NGCC_ERR_INVALID;
    if (pk_cap < KEM_PUBLICKEYBYTES || sk_cap < KEM_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
    ngcc_aigis_rng_begin();
    int rc = mkem_keygen(pk, sk);
    if (rc || ngcc_aigis_rng_failed()) {
        ngcc_aigis_wipe(pk, KEM_PUBLICKEYBYTES);
        ngcc_aigis_wipe(sk, KEM_SECRETKEYBYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}

static int enc_encaps(uint8_t *ct, size_t ct_cap, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pk_len) {
    if (!ct || !ss || !pk || pk_len != KEM_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
    if (ct_cap < KEM_CIPHERTEXTBYTES || ss_cap < KEM_BYTES) return NGCC_ERR_BUFFER;
    ngcc_aigis_rng_begin();
    int rc = mkem_enc((uint8_t *)pk, ss, ct);
    if (rc || ngcc_aigis_rng_failed()) {
        ngcc_aigis_wipe(ct, KEM_CIPHERTEXTBYTES);
        ngcc_aigis_wipe(ss, KEM_BYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}

static int enc_decaps(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t ct_len, const uint8_t *sk, size_t sk_len) {
    if (!ss || !ct || !sk || ct_len != KEM_CIPHERTEXTBYTES || sk_len != KEM_SECRETKEYBYTES) return NGCC_ERR_INVALID;
    if (ss_cap < KEM_BYTES) return NGCC_ERR_BUFFER;
    return mkem_dec((uint8_t *)sk, (uint8_t *)ct, ss) == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
}

static const ngcc_algorithm_v1 descriptor = {
    .abi_version = NGCC_ABI_VERSION, .kind = NGCC_KIND_KEM,
    .algorithm_id = "aigis-enc-plus", .parameter_id = "I-sha3",
    .implementation_id = "official-1c053133175cd189-reference-unpatched",
    .public_key_bytes = KEM_PUBLICKEYBYTES, .secret_key_bytes = KEM_SECRETKEYBYTES,
    .signature_bytes_max = 0, .ciphertext_bytes = KEM_CIPHERTEXTBYTES, .shared_secret_bytes = KEM_BYTES,
    .keypair = enc_keypair, .sign = NULL, .verify = NULL, .encaps = enc_encaps, .decaps = enc_decaps
};

NGCC_EXPORT const ngcc_algorithm_v1 *ngcc_aigis_enc_plus_i_reference_get_v1(void) { return &descriptor; }

