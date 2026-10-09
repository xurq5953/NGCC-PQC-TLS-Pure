#define _POSIX_C_SOURCE 200809L
#include "pqfin.h"

#include <limits.h>
#include <openssl/rand.h>
#include <oqs/oqs.h>

#include <stdlib.h>
#include <string.h>

#define ML_DSA_65_PUBLIC_KEY_BYTES OQS_SIG_ml_dsa_65_length_public_key
#define ML_DSA_65_PRIVATE_KEY_BYTES OQS_SIG_ml_dsa_65_length_secret_key
#define ML_DSA_65_SIGNATURE_BYTES OQS_SIG_ml_dsa_65_length_signature

typedef struct {
    OQS_SIG *sig;
    unsigned char *bytes;
    size_t length;
    int private_key;
} liboqs_key;

static int adapter_initialized;

static void secure_zero(unsigned char *bytes, size_t length) {
    volatile unsigned char *p = bytes;
    while (length-- > 0) {
        *p++ = 0;
    }
}

/* liboqs exposes a void RNG callback and its stock OpenSSL callback exits(1)
 * on RAND_bytes failure. Route failures through the registered runner handler
 * so the application can atomically record an internal error and exit 4. */
static void pqfin_randombytes(uint8_t *output, size_t length) {
    if (length != 0 && output == NULL) {
        pq_rng_failure();
    }

    size_t offset = 0;
    while (offset < length) {
        size_t remaining = length - offset;
        int chunk = remaining > (size_t)INT_MAX ? INT_MAX : (int)remaining;
        if (RAND_bytes(output + offset, chunk) != 1) {
            secure_zero(output, length);
            pq_rng_failure();
        }
        offset += (size_t)chunk;
    }
}

static OQS_SIG *new_signature(void) {
    if (!adapter_initialized) {
        return NULL;
    }
    OQS_SIG *sig = OQS_SIG_new(OQS_SIG_alg_ml_dsa_65);
    if (sig == NULL || sig->length_public_key != ML_DSA_65_PUBLIC_KEY_BYTES ||
        sig->length_secret_key != ML_DSA_65_PRIVATE_KEY_BYTES ||
        sig->length_signature != ML_DSA_65_SIGNATURE_BYTES) {
        OQS_SIG_free(sig);
        return NULL;
    }
    return sig;
}

static int liboqs_init(void) {
    OQS_init();
    /* This global liboqs hook is process-wide. The registered native runner is
     * intentionally single-operation/single-threaded; never install a
     * deterministic or test-only RNG in production. */
    OQS_randombytes_custom_algorithm(pqfin_randombytes);

    OQS_SIG *sig = OQS_SIG_new(OQS_SIG_alg_ml_dsa_65);
    if (sig == NULL || sig->length_public_key != ML_DSA_65_PUBLIC_KEY_BYTES ||
        sig->length_secret_key != ML_DSA_65_PRIVATE_KEY_BYTES ||
        sig->length_signature != ML_DSA_65_SIGNATURE_BYTES) {
        OQS_SIG_free(sig);
        adapter_initialized = 0;
        return PQ_UNAVAILABLE;
    }
    OQS_SIG_free(sig);
    adapter_initialized = 1;
    return PQ_OK;
}

static int liboqs_keygen(unsigned char **public_key, size_t *public_key_len,
                         unsigned char **private_key, size_t *private_key_len) {
    if (public_key == NULL || public_key_len == NULL || private_key == NULL ||
        private_key_len == NULL) {
        return PQ_INTERNAL;
    }
    *public_key = NULL;
    *private_key = NULL;
    *public_key_len = 0;
    *private_key_len = 0;

    OQS_SIG *sig = new_signature();
    if (sig == NULL) {
        return adapter_initialized ? PQ_UNAVAILABLE : PQ_INTERNAL;
    }

    unsigned char *pub = malloc(sig->length_public_key);
    unsigned char *priv = malloc(sig->length_secret_key);
    if (pub == NULL || priv == NULL) {
        free(pub);
        if (priv != NULL) {
            secure_zero(priv, sig->length_secret_key);
            free(priv);
        }
        OQS_SIG_free(sig);
        return PQ_INTERNAL;
    }

    OQS_STATUS status = OQS_SIG_keypair(sig, pub, priv);
    OQS_SIG_free(sig);
    if (status != OQS_SUCCESS) {
        secure_zero(priv, ML_DSA_65_PRIVATE_KEY_BYTES);
        free(priv);
        free(pub);
        return PQ_INTERNAL;
    }

    *public_key = pub;
    *public_key_len = ML_DSA_65_PUBLIC_KEY_BYTES;
    *private_key = priv;
    *private_key_len = ML_DSA_65_PRIVATE_KEY_BYTES;
    return PQ_OK;
}

static int liboqs_load_key(const unsigned char *bytes, size_t length,
                           int private_key, void **out_key) {
    if (out_key == NULL) {
        return PQ_INTERNAL;
    }
    *out_key = NULL;
    if (bytes == NULL || (private_key != 0 && private_key != 1)) {
        return PQ_BAD_KEY;
    }
    size_t expected = private_key ? ML_DSA_65_PRIVATE_KEY_BYTES
                                  : ML_DSA_65_PUBLIC_KEY_BYTES;
    if (length != expected) {
        return PQ_BAD_KEY;
    }

    OQS_SIG *sig = new_signature();
    if (sig == NULL) {
        return adapter_initialized ? PQ_UNAVAILABLE : PQ_INTERNAL;
    }
    liboqs_key *key = calloc(1, sizeof(*key));
    unsigned char *copy = malloc(expected);
    if (key == NULL || copy == NULL) {
        free(key);
        free(copy);
        OQS_SIG_free(sig);
        return PQ_INTERNAL;
    }

    memcpy(copy, bytes, expected);
    key->sig = sig;
    key->bytes = copy;
    key->length = expected;
    key->private_key = private_key;
    *out_key = key;
    return PQ_OK;
}

static void liboqs_free_key(void *opaque) {
    liboqs_key *key = opaque;
    if (key == NULL) {
        return;
    }
    if (key->private_key && key->bytes != NULL) {
        secure_zero(key->bytes, key->length);
    }
    free(key->bytes);
    OQS_SIG_free(key->sig);
    secure_zero((unsigned char *)key, sizeof(*key));
    free(key);
}

static int liboqs_sign(void *opaque, const unsigned char *message,
                       size_t message_len, unsigned char *signature,
                       size_t capacity, size_t *actual, uint64_t *compute_ns) {
    liboqs_key *key = opaque;
    if (actual == NULL || compute_ns == NULL) {
        return PQ_INTERNAL;
    }
    *actual = 0;
    *compute_ns = 0;
    if (key == NULL || key->sig == NULL || key->bytes == NULL ||
        !key->private_key || capacity < ML_DSA_65_SIGNATURE_BYTES ||
        signature == NULL || (message_len != 0 && message == NULL)) {
        return key != NULL && !key->private_key ? PQ_BAD_KEY : PQ_INTERNAL;
    }

    static const unsigned char empty_message = 0;
    const unsigned char *input = message_len == 0 ? &empty_message : message;
    size_t signed_len = 0;
    uint64_t start = pq_clock_ns();
    OQS_STATUS status = OQS_SIG_sign_with_ctx_str(
        key->sig, signature, &signed_len, input, message_len, NULL, 0,
        key->bytes);
    uint64_t elapsed = pq_clock_ns() - start;
    if (status != OQS_SUCCESS || signed_len == 0 ||
        signed_len > capacity || signed_len > ML_DSA_65_SIGNATURE_BYTES) {
        secure_zero(signature, capacity);
        return PQ_INTERNAL;
    }
    *actual = signed_len;
    *compute_ns = elapsed;
    return PQ_OK;
}

static int liboqs_verify(void *opaque, const unsigned char *message,
                         size_t message_len, const unsigned char *signature,
                         size_t signature_len, int *valid,
                         uint64_t *compute_ns) {
    liboqs_key *key = opaque;
    if (valid == NULL || compute_ns == NULL) {
        return PQ_INTERNAL;
    }
    *valid = 0;
    *compute_ns = 0;
    if (key == NULL || key->sig == NULL || key->bytes == NULL ||
        key->private_key || (message_len != 0 && message == NULL)) {
        return key != NULL && key->private_key ? PQ_BAD_KEY : PQ_INTERNAL;
    }

    /* ML-DSA-65 has a fixed encoded signature size. Reject malformed lengths
     * before the upstream decoder sees bytes, while treating them as ordinary
     * signature-invalid data. */
    if (signature == NULL || signature_len != ML_DSA_65_SIGNATURE_BYTES) {
        return PQ_OK;
    }

    static const unsigned char empty_message = 0;
    const unsigned char *input = message_len == 0 ? &empty_message : message;
    uint64_t start = pq_clock_ns();
    OQS_STATUS status = OQS_SIG_verify_with_ctx_str(
        key->sig, input, message_len, signature, signature_len, NULL, 0,
        key->bytes);
    uint64_t elapsed = pq_clock_ns() - start;
    if (status == OQS_SUCCESS) {
        *valid = 1;
        *compute_ns = elapsed;
        return PQ_OK;
    }
    if (status == OQS_ERROR) {
        *valid = 0;
        *compute_ns = elapsed;
        return PQ_OK;
    }
    return PQ_INTERNAL;
}

const pq_adapter pq_liboqs_adapter = {
    .algorithm = "ml-dsa",
    .parameter = "65",
    .implementation = "liboqs-auto",
    .public_format = "liboqs-raw",
    .private_format = "liboqs-raw",
    .signature_format = "liboqs-raw",
    .public_capacity = ML_DSA_65_PUBLIC_KEY_BYTES,
    .private_capacity = ML_DSA_65_PRIVATE_KEY_BYTES,
    .signature_capacity = ML_DSA_65_SIGNATURE_BYTES,
    .init = liboqs_init,
    .keygen = liboqs_keygen,
    .load_key = liboqs_load_key,
    .free_key = liboqs_free_key,
    .sign = liboqs_sign,
    .verify = liboqs_verify,
};
