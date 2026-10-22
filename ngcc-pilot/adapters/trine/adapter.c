#include <limits.h>
#include <stdlib.h>
#include <string.h>

#include "ngcc_adapter.h"
#include "api.h"

_Static_assert(PARAMS == 1, "This adapter selects TRINE Balanced-I only");
_Static_assert(sizeof(size_t) <= sizeof(unsigned long long), "size_t must fit the upstream length type");
_Static_assert(CRYPTO_PUBLICKEYBYTES == 16004 && CRYPTO_SECRETKEYBYTES == 32 && CRYPTO_BYTES == 3156, "Unexpected upstream parameter sizes");

static void clear_bytes(void *data, size_t length)
{
    volatile uint8_t *p = data;
    while (length--) *p++ = 0;
}

static int adapter_keypair(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap)
{
    if (!pk || !sk) return NGCC_ERR_INVALID;
    if (pk_cap < CRYPTO_PUBLICKEYBYTES || sk_cap < CRYPTO_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
    return crypto_sign_keypair(pk, sk) == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
}

static int adapter_sign(uint8_t *sig, size_t sig_cap, size_t *sig_len, const uint8_t *msg, size_t msg_len, const uint8_t *sk, size_t sk_len)
{
    unsigned long long attached_len = 0;
    if (sig_len) *sig_len = 0;
    if (!sig || !sig_len || !sk || (!msg && msg_len)) return NGCC_ERR_INVALID;
    if (sk_len != CRYPTO_SECRETKEYBYTES) return NGCC_ERR_INVALID;
    if (sig_cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (msg_len > SIZE_MAX - CRYPTO_BYTES || (unsigned long long)msg_len > ULLONG_MAX - CRYPTO_BYTES) return NGCC_ERR_INVALID;
    size_t attached_cap = CRYPTO_BYTES + msg_len;
    uint8_t *attached = malloc(attached_cap);
    if (!attached) return NGCC_ERR_INTERNAL;
    int result = NGCC_ERR_INTERNAL;
    if (crypto_sign(attached, &attached_len, msg, (unsigned long long)msg_len, sk) == 0 && attached_len == attached_cap) {
        memcpy(sig, attached, CRYPTO_BYTES);
        *sig_len = CRYPTO_BYTES;
        result = NGCC_OK;
    }
    clear_bytes(attached, attached_cap);
    free(attached);
    return result;
}

static int adapter_verify(const uint8_t *sig, size_t sig_len, const uint8_t *msg, size_t msg_len, const uint8_t *pk, size_t pk_len)
{
    if (!sig || !pk || (!msg && msg_len)) return NGCC_ERR_INVALID;
    if (pk_len != CRYPTO_PUBLICKEYBYTES || sig_len != CRYPTO_BYTES) return NGCC_ERR_INVALID;
    /* Upstream returns the same -1 for invalid signatures and its own internal
     * errors; the pilot cannot recover a more detailed failure category.
     */
    return crypto_sign_verify(sig, (unsigned long long)sig_len, msg, (unsigned long long)msg_len, pk) == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}

static const ngcc_algorithm_v1 descriptor = {
    .abi_version = NGCC_ABI_VERSION,
    .kind = NGCC_KIND_SIGNATURE,
    .algorithm_id = "ngcc-trine",
    .parameter_id = "balanced-i-sha3",
    .implementation_id = "reference-sha3",
    .public_key_bytes = CRYPTO_PUBLICKEYBYTES,
    .secret_key_bytes = CRYPTO_SECRETKEYBYTES,
    .signature_bytes_max = CRYPTO_BYTES,
    .ciphertext_bytes = 0,
    .shared_secret_bytes = 0,
    .keypair = adapter_keypair,
    .sign = adapter_sign,
    .verify = adapter_verify,
    .encaps = NULL,
    .decaps = NULL
};

NGCC_EXPORT const ngcc_algorithm_v1 *ngcc_trine_get_v1(void)
{
    return &descriptor;
}
