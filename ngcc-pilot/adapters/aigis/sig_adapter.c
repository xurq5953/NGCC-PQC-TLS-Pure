#include "ngcc_adapter.h"
#include "api.h"
#include "os_random.h"
#include <limits.h>
#include <string.h>

_Static_assert(PARAMS == 1, "Aigis-Sig+ pilot selects parameter I");
_Static_assert(PARAM_C == 24, "Unexpected I challenge weight");
_Static_assert(SIG_PUBLICKEYBYTES == 928, "Unexpected public key size");
_Static_assert(SIG_SECRETKEYBYTES == 2800, "Unexpected secret key size");
_Static_assert(SIG_BYTES == 2015, "Unexpected signature bound");

static int sig_keypair(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap) {
    if (!pk || !sk) return NGCC_ERR_INVALID;
    if (pk_cap < SIG_PUBLICKEYBYTES || sk_cap < SIG_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
    ngcc_aigis_rng_begin();
    int rc = msig_keygen(pk, sk);
    if (rc || ngcc_aigis_rng_failed()) {
        ngcc_aigis_wipe(pk, SIG_PUBLICKEYBYTES);
        ngcc_aigis_wipe(sk, SIG_SECRETKEYBYTES);
        return NGCC_ERR_INTERNAL;
    }
    return NGCC_OK;
}

/* Check HintPack's bounds and unique canonical encoding before the upstream
 * length-less unpacker. Does not modify any well-formed signature bytes. */
static int checked_hint_encoding(const uint8_t *sig, size_t len) {
    const size_t base = PARAM_L * POLZ_SIZE_PACKED + SEEDBYTES;
    if (len < SIG_MIN_SIZE_PACKED || len > SIG_MAX_SIZE_PACKED) return 0;
    const uint8_t *hint = sig + base;
    size_t segments = hint[0], count = 0;
    if (segments > PARAM_K * PARAM_N / SEC) return 0;
    size_t count_bytes = (segments + 1) / 2;
    if (base + 1 + count_bytes > len) return 0;
    if ((segments & 1) && (hint[count_bytes] & 0xf0)) return 0;
    for (size_t i = 0; i < segments; i++) count += (hint[1 + i / 2] >> (4 * (i & 1))) & 15;
    if (count > OMEGA) return 0;
    if (segments && (((hint[1 + (segments - 1) / 2] >> (4 * ((segments - 1) & 1))) & 15) == 0)) return 0;
    size_t position_bytes = (6 * count + 7) / 8;
    if (base + 1 + count_bytes + position_bytes != len) return 0;
    const uint8_t *positions = hint + 1 + count_bytes;
    if (position_bytes && ((6 * count) & 7) && (positions[position_bytes - 1] >> ((6 * count) & 7))) return 0;
    size_t index = 0;
    for (size_t segment = 0; segment < segments; segment++) {
        size_t n = (hint[1 + segment / 2] >> (4 * (segment & 1))) & 15;
        int previous = -1;
        for (size_t j = 0; j < n; j++, index++) {
            size_t bit = 6 * index, byte = bit / 8;
            unsigned value = positions[byte] >> (bit & 7);
            if ((bit & 7) > 2) value |= (unsigned)positions[byte + 1] << (8 - (bit & 7));
            value &= 63;
            if ((int)value <= previous) return 0;
            previous = (int)value;
        }
    }
    return 1;
}

static int sig_sign(uint8_t *sig, size_t cap, size_t *actual, const uint8_t *msg, size_t len, const uint8_t *sk, size_t sk_len) {
    if (actual) *actual = 0;
    if (!actual || !sig || !sk || (!msg && len) || sk_len != SIG_SECRETKEYBYTES) return NGCC_ERR_INVALID;
    if (cap < SIG_BYTES) return NGCC_ERR_BUFFER;
    if (len > (size_t)INT_MAX - SEEDBYTES - CRHBYTES) return NGCC_ERR_UNSUPPORTED;
    static uint8_t empty;
    unsigned long long outlen = 0;
    int rc = msig_sign((uint8_t *)sk, (uint8_t *)(msg ? msg : &empty), (unsigned long long)len, sig, &outlen);
    if (rc || outlen > cap || !checked_hint_encoding(sig, (size_t)outlen)) {
        ngcc_aigis_wipe(sig, SIG_BYTES);
        return NGCC_ERR_INTERNAL;
    }
    *actual = (size_t)outlen;
    return NGCC_OK;
}

static int sig_verify(const uint8_t *sig, size_t sig_len, const uint8_t *msg, size_t len, const uint8_t *pk, size_t pk_len) {
    if (!sig || !pk || (!msg && len) || pk_len != SIG_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
    if (len > (size_t)INT_MAX - SEEDBYTES - CRHBYTES) return NGCC_ERR_UNSUPPORTED;
    if (!checked_hint_encoding(sig, sig_len)) return NGCC_ERR_INVALID;
    static uint8_t empty;
    return msig_verf((uint8_t *)pk, (uint8_t *)sig, (unsigned long long)sig_len, (uint8_t *)(msg ? msg : &empty), (unsigned long long)len) == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}

static const ngcc_algorithm_v1 descriptor = {
    .abi_version = NGCC_ABI_VERSION, .kind = NGCC_KIND_SIGNATURE,
    .algorithm_id = "aigis-sig-plus", .parameter_id = "I-sha3",
    .implementation_id = "official-88242576a3ae8f9d-reference-local-fix1",
    .public_key_bytes = SIG_PUBLICKEYBYTES, .secret_key_bytes = SIG_SECRETKEYBYTES,
    .signature_bytes_max = SIG_BYTES, .ciphertext_bytes = 0, .shared_secret_bytes = 0,
    .keypair = sig_keypair, .sign = sig_sign, .verify = sig_verify, .encaps = NULL, .decaps = NULL
};

NGCC_EXPORT const ngcc_algorithm_v1 *ngcc_aigis_sig_i_get_v1(void) { return &descriptor; }

