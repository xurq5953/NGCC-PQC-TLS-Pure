#define _POSIX_C_SOURCE 200809L
#include "pqfin.h"

#include "api.h"

#include <stdlib.h>
#include <string.h>

/* Implemented by runtime_shim.c; using it here also makes its checked,
 * zeroing allocator a direct dependency of the adapter archive. */
void *pqmagic_checked_malloc(size_t length);
void pqmagic_checked_free(void *pointer);

#if AIGIS_SIG_MODE != 2
#error "The P04 adapter is locked to Aigis-sig MODE2."
#endif
#ifdef USE_SHAKE
#error "The P04 adapter is locked to the upstream SM3 default."
#endif

#define AIGIS_PUBLIC_KEY_BYTES 1312u
#define AIGIS_PRIVATE_KEY_BYTES 3376u
#define AIGIS_SIGNATURE_BYTES 2445u
#define AIGIS_MAX_MESSAGE_BYTES 4096u
#define AIGIS_KEY_MAGIC UINT64_C(0x5041464947495332)

_Static_assert(SIG_PUBLICKEYBYTES == AIGIS_PUBLIC_KEY_BYTES,
               "frozen Aigis-sig MODE2 public-key size changed");
_Static_assert(SIG_SECRETKEYBYTES == AIGIS_PRIVATE_KEY_BYTES,
               "frozen Aigis-sig MODE2 secret-key size changed");
_Static_assert(SIG_BYTES == AIGIS_SIGNATURE_BYTES,
               "frozen Aigis-sig MODE2 signature size changed");

typedef struct {
    uint64_t magic;
    size_t length;
    unsigned char *bytes;
    int private_key;
} aigis_key;

static int adapter_initialized;

static void clear_bytes(unsigned char *bytes, size_t length) {
    volatile unsigned char *cursor = bytes;
    while (bytes != NULL && length > 0) {
        *cursor++ = 0;
        length--;
    }
}

static int aigis_init(void) {
    adapter_initialized = 1;
    return PQ_OK;
}

static int aigis_keygen(unsigned char **public_key, size_t *public_key_len,
                        unsigned char **private_key,
                        size_t *private_key_len) {
    if (public_key == NULL || public_key_len == NULL || private_key == NULL ||
        private_key_len == NULL) {
        return PQ_INTERNAL;
    }
    *public_key = NULL;
    *private_key = NULL;
    *public_key_len = 0;
    *private_key_len = 0;
    if (!adapter_initialized) {
        return PQ_INTERNAL;
    }

    unsigned char *public_bytes = malloc(AIGIS_PUBLIC_KEY_BYTES);
    unsigned char *private_bytes = malloc(AIGIS_PRIVATE_KEY_BYTES);
    if (public_bytes == NULL || private_bytes == NULL) {
        free(public_bytes);
        pq_clear_free(private_bytes, AIGIS_PRIVATE_KEY_BYTES);
        return PQ_INTERNAL;
    }

    if (crypto_sign_keypair(public_bytes, private_bytes) != 0) {
        free(public_bytes);
        pq_clear_free(private_bytes, AIGIS_PRIVATE_KEY_BYTES);
        return PQ_INTERNAL;
    }

    *public_key = public_bytes;
    *public_key_len = AIGIS_PUBLIC_KEY_BYTES;
    *private_key = private_bytes;
    *private_key_len = AIGIS_PRIVATE_KEY_BYTES;
    return PQ_OK;
}

static int aigis_load_key(const unsigned char *bytes, size_t length,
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

    size_t expected = private_key ? AIGIS_PRIVATE_KEY_BYTES
                                  : AIGIS_PUBLIC_KEY_BYTES;
    if (length != expected) {
        return PQ_BAD_KEY;
    }

    aigis_key *key = pqmagic_checked_malloc(sizeof(*key));
    unsigned char *copy = pqmagic_checked_malloc(expected);
    memset(key, 0, sizeof(*key));

    memcpy(copy, bytes, expected);
    key->magic = AIGIS_KEY_MAGIC;
    key->length = expected;
    key->bytes = copy;
    key->private_key = private_key;
    *out_key = key;
    return PQ_OK;
}

static void aigis_free_key(void *opaque) {
    aigis_key *key = opaque;
    if (key == NULL) {
        return;
    }
    if (key->magic == AIGIS_KEY_MAGIC) {
        pqmagic_checked_free(key->bytes);
        pqmagic_checked_free(key);
        return;
    }
    pq_allocation_failure();
}

static int aigis_sign(void *opaque, const unsigned char *message,
                      size_t message_len, unsigned char *signature,
                      size_t capacity, size_t *actual,
                      uint64_t *compute_ns) {
    aigis_key *key = opaque;
    if (actual == NULL || compute_ns == NULL) {
        return PQ_INTERNAL;
    }
    *actual = 0;
    *compute_ns = 0;
    if (key == NULL || key->magic != AIGIS_KEY_MAGIC || key->bytes == NULL) {
        return PQ_BAD_KEY;
    }
    if (!key->private_key) {
        return PQ_BAD_KEY;
    }
    if (message_len != 0 && message == NULL) {
        return PQ_INTERNAL;
    }
    if (message_len > AIGIS_MAX_MESSAGE_BYTES) {
        return PQ_LIMIT;
    }
    if (signature == NULL || capacity < AIGIS_SIGNATURE_BYTES) {
        return PQ_INTERNAL;
    }

    /* The upstream API copies even a zero-length message, so provide a valid
     * pointer for the empty case. Passing an empty context makes it sign
     * exactly 00 00 || message, as confirmed against its internal verifier. */
    static const unsigned char empty_message = 0;
    const unsigned char *input = message_len == 0 ? &empty_message : message;
    size_t signature_len = 0;
    uint64_t started = pq_clock_ns();
    int result = crypto_sign_signature(signature, &signature_len, input,
                                       message_len, NULL, 0, key->bytes);
    uint64_t elapsed = pq_clock_ns() - started;
    if (result != 0 || signature_len != AIGIS_SIGNATURE_BYTES) {
        clear_bytes(signature, AIGIS_SIGNATURE_BYTES);
        return PQ_INTERNAL;
    }

    *actual = signature_len;
    *compute_ns = elapsed;
    return PQ_OK;
}

static int aigis_verify(void *opaque, const unsigned char *message,
                        size_t message_len, const unsigned char *signature,
                        size_t signature_len, int *valid,
                        uint64_t *compute_ns) {
    aigis_key *key = opaque;
    if (valid == NULL || compute_ns == NULL) {
        return PQ_INTERNAL;
    }
    *valid = 0;
    *compute_ns = 0;
    if (key == NULL || key->magic != AIGIS_KEY_MAGIC || key->bytes == NULL) {
        return PQ_BAD_KEY;
    }
    if (key->private_key) {
        return PQ_BAD_KEY;
    }
    if (message_len != 0 && message == NULL) {
        return PQ_INTERNAL;
    }
    if (message_len > AIGIS_MAX_MESSAGE_BYTES) {
        return PQ_LIMIT;
    }

    /* The frozen upstream verifier accepts every length >= SIG_BYTES and
     * ignores a trailing suffix. Enforce this fixed-format ABI before calling
     * it so a longer encoding cannot be reported as valid. */
    if (signature == NULL || signature_len != AIGIS_SIGNATURE_BYTES) {
        return PQ_OK;
    }

    static const unsigned char empty_message = 0;
    const unsigned char *input = message_len == 0 ? &empty_message : message;
    uint64_t started = pq_clock_ns();
    int result = crypto_sign_verify(signature, signature_len, input,
                                    message_len, NULL, 0, key->bytes);
    uint64_t elapsed = pq_clock_ns() - started;
    *compute_ns = elapsed;
    if (result == 0) {
        *valid = 1;
    }
    /* With empty context, a nonzero upstream return is invalid signature data.
     * Allocation failures cannot reach this branch: runtime_shim terminates
     * through the runner's fatal exit-4 handler. */
    return PQ_OK;
}

const pq_adapter pq_aigis_adapter = {
    .algorithm = "aigis-sig",
    .parameter = "mode2-sm3",
    .implementation = "pqmagic-ref",
    .public_format = "pqmagic-aigis-sig2-sm3-raw",
    .private_format = "pqmagic-aigis-sig2-sm3-raw",
    .signature_format = "pqmagic-aigis-sig2-sm3-raw",
    .public_capacity = AIGIS_PUBLIC_KEY_BYTES,
    .private_capacity = AIGIS_PRIVATE_KEY_BYTES,
    .signature_capacity = AIGIS_SIGNATURE_BYTES,
    .init = aigis_init,
    .keygen = aigis_keygen,
    .load_key = aigis_load_key,
    .free_key = aigis_free_key,
    .sign = aigis_sign,
    .verify = aigis_verify,
};
