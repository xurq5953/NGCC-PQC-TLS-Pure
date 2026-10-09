#define _POSIX_C_SOURCE 200809L
#include "pqfin_kem.h"

#include <limits.h>
#include <openssl/rand.h>
#include <oqs/kem_ml_kem.h>
#include <oqs/oqs.h>

#include <stdlib.h>
#include <string.h>

#define ML_KEM_768_PUBLIC_KEY_BYTES OQS_KEM_ml_kem_768_length_public_key
#define ML_KEM_768_PRIVATE_KEY_BYTES OQS_KEM_ml_kem_768_length_secret_key
#define ML_KEM_768_CIPHERTEXT_BYTES OQS_KEM_ml_kem_768_length_ciphertext
#define ML_KEM_768_SHARED_SECRET_BYTES OQS_KEM_ml_kem_768_length_shared_secret

typedef struct {
    unsigned char *bytes;
    size_t length;
    int private_key;
} mlkem_key;

static int adapter_initialized;

static void secure_zero(unsigned char *bytes, size_t length) {
    volatile unsigned char *p = bytes;
    while (length-- > 0) {
        *p++ = 0;
    }
}

static void clear_output(unsigned char *bytes, size_t capacity) {
    if (bytes != NULL && capacity != 0) {
        secure_zero(bytes, capacity);
    }
}

/* liboqs's callback has a void ABI. Never return partial or uninitialized
 * entropy after OpenSSL fails; route that condition through the runner's
 * fixed exit-4 failure hook. */
static void pqfin_randombytes(uint8_t *output, size_t length) {
    if (length != 0 && output == NULL) {
        pq_rng_failure();
    }

    size_t offset = 0;
    while (offset < length) {
        const size_t remaining = length - offset;
        const int chunk = remaining > (size_t)INT_MAX ? INT_MAX : (int)remaining;
        if (RAND_bytes(output + offset, chunk) != 1) {
            secure_zero(output, length);
            pq_rng_failure();
        }
        offset += (size_t)chunk;
    }
}

static int mlkem_init(void) {
    OQS_init();
    /* liboqs stores one process-wide callback. The PQFIN runner is serial and
     * production always uses OpenSSL's cryptographic RNG, never a fixed seed. */
    OQS_randombytes_custom_algorithm(pqfin_randombytes);

    OQS_KEM *kem = OQS_KEM_new(OQS_KEM_alg_ml_kem_768);
    if (kem == NULL ||
        kem->length_public_key != ML_KEM_768_PUBLIC_KEY_BYTES ||
        kem->length_secret_key != ML_KEM_768_PRIVATE_KEY_BYTES ||
        kem->length_ciphertext != ML_KEM_768_CIPHERTEXT_BYTES ||
        kem->length_shared_secret != ML_KEM_768_SHARED_SECRET_BYTES) {
        OQS_KEM_free(kem);
        adapter_initialized = 0;
        return PQ_UNAVAILABLE;
    }
    OQS_KEM_free(kem);
    adapter_initialized = 1;
    return PQ_OK;
}

static int mlkem_keygen(unsigned char **public_key, size_t *public_key_len,
                        unsigned char **private_key, size_t *private_key_len) {
    if (public_key == NULL || public_key_len == NULL || private_key == NULL ||
        private_key_len == NULL) {
        return PQ_INTERNAL;
    }
    *public_key = NULL;
    *public_key_len = 0;
    *private_key = NULL;
    *private_key_len = 0;
    if (!adapter_initialized) {
        return PQ_INTERNAL;
    }

    unsigned char *pub = malloc(ML_KEM_768_PUBLIC_KEY_BYTES);
    unsigned char *priv = malloc(ML_KEM_768_PRIVATE_KEY_BYTES);
    if (pub == NULL || priv == NULL) {
        free(pub);
        if (priv != NULL) {
            pq_clear_free(priv, ML_KEM_768_PRIVATE_KEY_BYTES);
        }
        return PQ_INTERNAL;
    }

    const OQS_STATUS status =
        OQS_KEM_ml_kem_768_keypair(pub, priv);
    if (status != OQS_SUCCESS) {
        free(pub);
        pq_clear_free(priv, ML_KEM_768_PRIVATE_KEY_BYTES);
        return PQ_INTERNAL;
    }

    *public_key = pub;
    *public_key_len = ML_KEM_768_PUBLIC_KEY_BYTES;
    *private_key = priv;
    *private_key_len = ML_KEM_768_PRIVATE_KEY_BYTES;
    return PQ_OK;
}

static int mlkem_load_key(const unsigned char *bytes, size_t length,
                          int private_key, void **out_key) {
    if (out_key == NULL) {
        return PQ_INTERNAL;
    }
    *out_key = NULL;
    if (!adapter_initialized) {
        return PQ_INTERNAL;
    }
    if (bytes == NULL || (private_key != 0 && private_key != 1)) {
        return PQ_BAD_KEY;
    }

    const size_t expected = private_key ? ML_KEM_768_PRIVATE_KEY_BYTES
                                        : ML_KEM_768_PUBLIC_KEY_BYTES;
    if (length != expected) {
        return PQ_BAD_KEY;
    }

    mlkem_key *key = calloc(1, sizeof(*key));
    unsigned char *copy = malloc(expected);
    if (key == NULL || copy == NULL) {
        free(key);
        free(copy);
        return PQ_INTERNAL;
    }

    memcpy(copy, bytes, expected);
    key->bytes = copy;
    key->length = expected;
    key->private_key = private_key;
    *out_key = key;
    return PQ_OK;
}

static void mlkem_free_key(void *opaque) {
    mlkem_key *key = opaque;
    if (key == NULL) {
        return;
    }
    if (key->private_key) {
        pq_clear_free(key->bytes, key->length);
    } else {
        free(key->bytes);
    }
    pq_clear_free((unsigned char *)key, sizeof(*key));
}

static int mlkem_encaps(void *opaque, unsigned char *ciphertext,
                        size_t ciphertext_capacity, size_t *actual,
                        unsigned char *secret, size_t secret_capacity,
                        size_t *secret_length, uint64_t *compute_ns) {
    mlkem_key *key = opaque;
    if (actual != NULL) {
        *actual = 0;
    }
    if (secret_length != NULL) {
        *secret_length = 0;
    }
    if (compute_ns != NULL) {
        *compute_ns = 0;
    }
    clear_output(ciphertext, ciphertext_capacity);
    clear_output(secret, secret_capacity);

    if (actual == NULL || secret_length == NULL || compute_ns == NULL ||
        ciphertext == NULL || secret == NULL) {
        return PQ_INTERNAL;
    }
    if (key == NULL || key->bytes == NULL || key->private_key ||
        key->length != ML_KEM_768_PUBLIC_KEY_BYTES) {
        return PQ_BAD_KEY;
    }
    if (!adapter_initialized ||
        ciphertext_capacity < ML_KEM_768_CIPHERTEXT_BYTES ||
        secret_capacity < ML_KEM_768_SHARED_SECRET_BYTES) {
        return PQ_INTERNAL;
    }

    const uint64_t start = pq_clock_ns();
    const OQS_STATUS status =
        OQS_KEM_ml_kem_768_encaps(ciphertext, secret, key->bytes);
    const uint64_t elapsed = pq_clock_ns() - start;
    if (status != OQS_SUCCESS) {
        clear_output(ciphertext, ciphertext_capacity);
        clear_output(secret, secret_capacity);
        return PQ_INTERNAL;
    }

    *actual = ML_KEM_768_CIPHERTEXT_BYTES;
    *secret_length = ML_KEM_768_SHARED_SECRET_BYTES;
    *compute_ns = elapsed;
    return PQ_OK;
}

static int mlkem_decaps(void *opaque, const unsigned char *ciphertext,
                        size_t ciphertext_length, unsigned char *secret,
                        size_t capacity, size_t *actual,
                        uint64_t *compute_ns) {
    mlkem_key *key = opaque;
    if (actual != NULL) {
        *actual = 0;
    }
    if (compute_ns != NULL) {
        *compute_ns = 0;
    }
    clear_output(secret, capacity);

    if (actual == NULL || compute_ns == NULL || secret == NULL) {
        return PQ_INTERNAL;
    }
    if (key == NULL || key->bytes == NULL || !key->private_key ||
        key->length != ML_KEM_768_PRIVATE_KEY_BYTES) {
        return PQ_BAD_KEY;
    }
    /* Reject malformed framing before calling ML-KEM. A fixed-length altered
     * ciphertext is deliberately passed through for upstream implicit reject. */
    if (ciphertext == NULL ||
        ciphertext_length != ML_KEM_768_CIPHERTEXT_BYTES) {
        return PQ_BAD_KEY;
    }
    if (!adapter_initialized || capacity < ML_KEM_768_SHARED_SECRET_BYTES) {
        return PQ_INTERNAL;
    }

    const uint64_t start = pq_clock_ns();
    const OQS_STATUS status =
        OQS_KEM_ml_kem_768_decaps(secret, ciphertext, key->bytes);
    const uint64_t elapsed = pq_clock_ns() - start;
    if (status != OQS_SUCCESS) {
        clear_output(secret, capacity);
        return PQ_INTERNAL;
    }

    *actual = ML_KEM_768_SHARED_SECRET_BYTES;
    *compute_ns = elapsed;
    return PQ_OK;
}

/* Metadata only: KEM registrations never use this descriptor for payment
 * signing. The ABI's third format/length slots identify ciphertext bytes. */
static const pq_adapter pq_mlkem_descriptor = {
    .algorithm = "ml-kem",
    .parameter = "768",
    .implementation = "liboqs-auto",
    .public_format = "liboqs-raw",
    .private_format = "liboqs-raw",
    .signature_format = "liboqs-raw",
    .public_capacity = ML_KEM_768_PUBLIC_KEY_BYTES,
    .private_capacity = ML_KEM_768_PRIVATE_KEY_BYTES,
    .signature_capacity = ML_KEM_768_CIPHERTEXT_BYTES,
    .init = NULL,
    .keygen = NULL,
    .load_key = NULL,
    .free_key = NULL,
    .sign = NULL,
    .verify = NULL,
};

const pq_kem_adapter pq_mlkem_adapter = {
    .key_descriptor = &pq_mlkem_descriptor,
    .ciphertext_capacity = ML_KEM_768_CIPHERTEXT_BYTES,
    .secret_capacity = ML_KEM_768_SHARED_SECRET_BYTES,
    .init = mlkem_init,
    .keygen = mlkem_keygen,
    .load_key = mlkem_load_key,
    .free_key = mlkem_free_key,
    .encaps = mlkem_encaps,
    .decaps = mlkem_decaps,
};
