#include "ngcc_adapter.h"
#include <stdlib.h>
#include <string.h>
#if defined(NGCC_SQISIGN)
#include "sig.h"
#include "sqisigndim2.h"
#define CRYPTO_PUBLICKEYBYTES PUBLICKEY_BYTES
#define CRYPTO_SECRETKEYBYTES SECRETKEY_BYTES
#define CRYPTO_BYTES SIGNATURE_LEN
#define crypto_sign_keypair sqisign_keypair
#elif defined(NGCC_SIG_API)
#include "SIG_AlgorithmInstance.h"
#define CRYPTO_PUBLICKEYBYTES SIG_PK_BYTES
#define CRYPTO_SECRETKEYBYTES SIG_SK_BYTES
#define CRYPTO_BYTES SIG_SN_BYTES
#else
#include "api.h"
#endif

static int keypair(uint8_t *pk, size_t pc, uint8_t *sk, size_t sc) {
    if (!pk || !sk || pc < CRYPTO_PUBLICKEYBYTES || sc < CRYPTO_SECRETKEYBYTES) return NGCC_ERR_BUFFER;
#ifdef NGCC_SIG_API
    unsigned long long plen = pc, slen = sc;
    return sig_keygen(pk, &plen, sk, &slen) == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
#else
    return crypto_sign_keypair(pk, sk) == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
#endif
}

static int sign_message(uint8_t *sig, size_t cap, size_t *len, const uint8_t *msg, size_t n, const uint8_t *sk, size_t sk_len) {
    if (!sig || !len || !sk || (!msg && n) || cap < CRYPTO_BYTES) return NGCC_ERR_BUFFER;
    if (sk_len != CRYPTO_SECRETKEYBYTES) return NGCC_ERR_INVALID;
#if defined(NGCC_GREATWALL)
    if (n > SIZE_MAX - CRYPTO_BYTES) return NGCC_ERR_INVALID;
    uint8_t *combined = malloc(n + CRYPTO_BYTES);
    if (!combined) return NGCC_ERR_INTERNAL;
    unsigned long long total = 0;
    int rc = crypto_sign(combined, &total, msg, n, sk);
    if (rc == 0 && total == n + CRYPTO_BYTES) {
        memcpy(sig, combined + n, CRYPTO_BYTES);
        *len = CRYPTO_BYTES;
    } else rc = NGCC_ERR_INTERNAL;
    free(combined);
#elif defined(NGCC_SQISIGN)
    unsigned long long produced = cap;
    int rc = sqisign_signature(sig, &produced, msg, n, sk);
    *len = produced;
#elif defined(NGCC_SIG_API)
    unsigned long long produced = cap;
    int rc = sig_sign((uint8_t *)sk, sk_len, (uint8_t *)msg, n, sig, &produced);
    *len = produced;
#else
    int rc = crypto_sign_signature(sig, len, msg, n, sk);
#endif
    return rc == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
}

static int verify_message(const uint8_t *sig, size_t len, const uint8_t *msg, size_t n, const uint8_t *pk, size_t pk_len) {
    if (!sig || !pk || (!msg && n) || !len || len > CRYPTO_BYTES || pk_len != CRYPTO_PUBLICKEYBYTES) return NGCC_ERR_INVALID;
#if defined(NGCC_GREATWALL)
    if (len != CRYPTO_BYTES || n > SIZE_MAX - len) return NGCC_ERR_INVALID;
    uint8_t *combined = malloc(n + len), *recovered = malloc(n ? n : 1);
    if (!combined || !recovered) { free(combined); free(recovered); return NGCC_ERR_INTERNAL; }
    if (n) memcpy(combined, msg, n);
    memcpy(combined + n, sig, len);
    unsigned long long recovered_len = 0;
    int rc = crypto_sign_open(recovered, &recovered_len, combined, n + len, pk);
    if (rc == 0 && (recovered_len != n || (n && memcmp(recovered, msg, n)))) rc = NGCC_ERR_INVALID;
    free(combined); free(recovered);
#elif defined(NGCC_SQISIGN)
    int rc = sqisign_verify(msg, n, sig, len, pk);
#elif defined(NGCC_SIG_API)
    int rc = sig_verify((uint8_t *)pk, pk_len, (uint8_t *)sig, len, (uint8_t *)msg, n);
#else
    int rc = crypto_sign_verify(sig, len, msg, n, pk);
#endif
    return rc == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}

static const ngcc_algorithm_v1 descriptor = {
    .abi_version = NGCC_ABI_VERSION, .kind = NGCC_KIND_SIGNATURE,
    .algorithm_id = NGCC_ALGORITHM, .parameter_id = NGCC_PARAMETER,
    .implementation_id = NGCC_IMPLEMENTATION,
    .public_key_bytes = CRYPTO_PUBLICKEYBYTES, .secret_key_bytes = CRYPTO_SECRETKEYBYTES,
    .signature_bytes_max = CRYPTO_BYTES, .keypair = keypair,
    .sign = sign_message, .verify = verify_message,
};
NGCC_EXPORT const ngcc_algorithm_v1 *NGCC_GETTER(void) { return &descriptor; }
