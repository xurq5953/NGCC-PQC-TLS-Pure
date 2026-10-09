#define _POSIX_C_SOURCE 200809L
#include "pqfin.h"
#include "pqfin_kem.h"

#include <openssl/crypto.h>
#include <openssl/rand.h>
#include <oqs/kem_ml_kem.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static unsigned assertions;
static unsigned skipped;
static unsigned keygen_calls;
static unsigned encaps_calls;
static unsigned decaps_calls;
static int fail_rand_bytes;

int __real_RAND_bytes(unsigned char *buffer, int length);

int __wrap_RAND_bytes(unsigned char *buffer, int length) {
    if (fail_rand_bytes) {
        if (buffer != NULL && length > 0) {
            memset(buffer, 0, (size_t)length);
        }
        return 0;
    }
    return __real_RAND_bytes(buffer, length);
}

static void rng_failure_exit4(void) {
    _Exit(4);
}

static void check(int condition, const char *label) {
    assertions++;
    if (!condition) {
        fprintf(stderr, "ML-KEM adapter assertion %u failed: %s\n", assertions,
                label);
        exit(1);
    }
}

static int all_zero(const unsigned char *bytes, size_t length) {
    for (size_t i = 0; i < length; i++) {
        if (bytes[i] != 0) {
            return 0;
        }
    }
    return 1;
}

static void wipe_stack_buffer(unsigned char *buffer, size_t length) {
    volatile unsigned char *wipe = buffer;
    while (length > 0) {
        *wipe++ = 0;
        length--;
    }
}

static void test_rng_failure(const pq_kem_adapter *adapter) {
    const pid_t child = fork();
    check(child >= 0, "fork isolates injected RNG failure");
    if (child == 0) {
        pq_set_rng_failure_handler(rng_failure_exit4);
        fail_rand_bytes = 1;
        unsigned char *public_key = NULL;
        unsigned char *private_key = NULL;
        size_t public_key_len = 0;
        size_t private_key_len = 0;
        (void)adapter->keygen(&public_key, &public_key_len, &private_key,
                              &private_key_len);
        _Exit(99); /* The RNG failure hook must not return to liboqs. */
    }

    int status = 0;
    check(waitpid(child, &status, 0) == child,
          "wait for injected RNG failure child");
    check(WIFEXITED(status) && WEXITSTATUS(status) == 4,
          "RAND_bytes failure reaches native internal-error exit 4");
}

int main(void) {
    const pq_kem_adapter *adapter = &pq_mlkem_adapter;
    const pq_adapter *descriptor = adapter->key_descriptor;

    check(descriptor != NULL, "metadata descriptor is present");
    check(strcmp(descriptor->algorithm, "ml-kem") == 0,
          "algorithm id is ML-KEM");
    check(strcmp(descriptor->parameter, "768") == 0,
          "parameter id is 768");
    check(strcmp(descriptor->implementation, "liboqs-auto") == 0,
          "implementation is reported as liboqs auto");
    check(strcmp(descriptor->public_format, "liboqs-raw") == 0 &&
              strcmp(descriptor->private_format, "liboqs-raw") == 0 &&
              strcmp(descriptor->signature_format, "liboqs-raw") == 0,
          "public, private, and ciphertext metadata use raw liboqs format");
    check(descriptor->public_capacity ==
                  OQS_KEM_ml_kem_768_length_public_key &&
              descriptor->private_capacity ==
                  OQS_KEM_ml_kem_768_length_secret_key &&
              descriptor->signature_capacity ==
                  OQS_KEM_ml_kem_768_length_ciphertext,
          "descriptor lengths match the frozen liboqs header");
    check(adapter->ciphertext_capacity ==
                  OQS_KEM_ml_kem_768_length_ciphertext &&
              adapter->secret_capacity ==
                  OQS_KEM_ml_kem_768_length_shared_secret,
          "KEM ciphertext and shared-secret lengths match the frozen header");
    check(descriptor->init == NULL && descriptor->keygen == NULL &&
              descriptor->load_key == NULL && descriptor->free_key == NULL &&
              descriptor->sign == NULL && descriptor->verify == NULL,
          "metadata descriptor cannot be used as a payment signer");
    check(adapter->init() == PQ_OK, "adapter initializes locked ML-KEM-768");
    pq_set_rng_failure_handler(rng_failure_exit4);

    enum { ROUNDTRIPS = 64 };
    for (unsigned round = 0; round < ROUNDTRIPS; round++) {
        unsigned char *public_bytes = NULL;
        unsigned char *private_bytes = NULL;
        size_t public_len = 0;
        size_t private_len = 0;
        check(adapter->keygen(&public_bytes, &public_len, &private_bytes,
                              &private_len) == PQ_OK,
              "real ML-KEM key generation succeeds");
        keygen_calls++;
        check(public_bytes != NULL &&
                  public_len == OQS_KEM_ml_kem_768_length_public_key,
              "generated public key has exact frozen length");
        check(private_bytes != NULL &&
                  private_len == OQS_KEM_ml_kem_768_length_secret_key,
              "generated private key has exact frozen length");

        void *public_key = NULL;
        void *private_key = NULL;
        check(adapter->load_key(public_bytes, public_len, 0, &public_key) ==
                  PQ_OK &&
                  public_key != NULL,
              "load generated public key");
        check(adapter->load_key(private_bytes, private_len, 1, &private_key) ==
                  PQ_OK &&
                  private_key != NULL,
              "load generated private key");

        unsigned char ciphertext[OQS_KEM_ml_kem_768_length_ciphertext];
        unsigned char encapsulated_secret[
            OQS_KEM_ml_kem_768_length_shared_secret];
        unsigned char decapsulated_secret[
            OQS_KEM_ml_kem_768_length_shared_secret];
        memset(ciphertext, 0xa5, sizeof(ciphertext));
        memset(encapsulated_secret, 0xa5, sizeof(encapsulated_secret));
        memset(decapsulated_secret, 0xa5, sizeof(decapsulated_secret));
        size_t ciphertext_len = 0;
        size_t encapsulated_secret_len = 0;
        size_t decapsulated_secret_len = 0;
        uint64_t encaps_ns = 0;
        uint64_t decaps_ns = 0;

        check(adapter->encaps(public_key, ciphertext, sizeof(ciphertext),
                              &ciphertext_len, encapsulated_secret,
                              sizeof(encapsulated_secret),
                              &encapsulated_secret_len, &encaps_ns) == PQ_OK,
              "real ML-KEM encapsulation succeeds");
        encaps_calls++;
        check(ciphertext_len == sizeof(ciphertext) &&
                  encapsulated_secret_len == sizeof(encapsulated_secret),
              "encapsulation reports exact ciphertext and secret sizes");
        check(encaps_ns > 0, "encapsulation compute time covers the call");
        check(adapter->decaps(private_key, ciphertext, ciphertext_len,
                              decapsulated_secret,
                              sizeof(decapsulated_secret),
                              &decapsulated_secret_len, &decaps_ns) == PQ_OK,
              "real ML-KEM decapsulation succeeds");
        decaps_calls++;
        check(decapsulated_secret_len == sizeof(decapsulated_secret),
              "decapsulation reports exact shared-secret size");
        check(decaps_ns > 0, "decapsulation compute time covers the call");
        check(CRYPTO_memcmp(encapsulated_secret, decapsulated_secret,
                            sizeof(encapsulated_secret)) == 0,
              "encapsulation and decapsulation secrets match in memory");

        adapter->free_key(public_key);
        adapter->free_key(private_key);
        free(public_bytes);
        pq_clear_free(private_bytes, private_len);
        wipe_stack_buffer(encapsulated_secret, sizeof(encapsulated_secret));
        wipe_stack_buffer(decapsulated_secret, sizeof(decapsulated_secret));
        wipe_stack_buffer(ciphertext, sizeof(ciphertext));
    }

    /* Generate a distinct recipient key and check the decapsulated rejection
     * secret only in memory. Its bytes are never printed or serialized. */
    unsigned char *public_a_bytes = NULL;
    unsigned char *private_a_bytes = NULL;
    unsigned char *public_b_bytes = NULL;
    unsigned char *private_b_bytes = NULL;
    size_t public_a_len = 0;
    size_t private_a_len = 0;
    size_t public_b_len = 0;
    size_t private_b_len = 0;
    check(adapter->keygen(&public_a_bytes, &public_a_len, &private_a_bytes,
                          &private_a_len) == PQ_OK,
          "generate sender key for wrong-key case");
    keygen_calls++;
    check(adapter->keygen(&public_b_bytes, &public_b_len, &private_b_bytes,
                          &private_b_len) == PQ_OK,
          "generate independent wrong recipient key");
    keygen_calls++;
    void *public_a = NULL;
    void *private_a = NULL;
    void *private_b = NULL;
    check(adapter->load_key(public_a_bytes, public_a_len, 0, &public_a) ==
              PQ_OK &&
              adapter->load_key(private_a_bytes, private_a_len, 1,
                                &private_a) == PQ_OK &&
              adapter->load_key(private_b_bytes, private_b_len, 1,
                                &private_b) == PQ_OK,
          "load sender and recipient keys");
    unsigned char wrong_key_ct[OQS_KEM_ml_kem_768_length_ciphertext];
    unsigned char sender_secret[OQS_KEM_ml_kem_768_length_shared_secret];
    unsigned char rejected_secret[OQS_KEM_ml_kem_768_length_shared_secret];
    size_t wrong_key_ct_len = 0;
    size_t sender_secret_len = 0;
    size_t rejected_secret_len = 0;
    uint64_t compute_ns = 0;
    check(adapter->encaps(public_a, wrong_key_ct, sizeof(wrong_key_ct),
                          &wrong_key_ct_len, sender_secret,
                          sizeof(sender_secret), &sender_secret_len,
                          &compute_ns) == PQ_OK,
          "encapsulate for sender key");
    encaps_calls++;
    check(adapter->decaps(private_b, wrong_key_ct, wrong_key_ct_len,
                          rejected_secret, sizeof(rejected_secret),
                          &rejected_secret_len, &compute_ns) == PQ_OK,
          "wrong-key ML-KEM decapsulation follows implicit rejection");
    decaps_calls++;
    check(rejected_secret_len == sizeof(rejected_secret),
          "wrong-key rejection still returns fixed-size secret");
    check(CRYPTO_memcmp(sender_secret, rejected_secret,
                        sizeof(sender_secret)) != 0,
          "wrong-key rejection secret differs from sender secret");

    unsigned char bitflipped_ct[OQS_KEM_ml_kem_768_length_ciphertext];
    memcpy(bitflipped_ct, wrong_key_ct, sizeof(bitflipped_ct));
    bitflipped_ct[0] ^= 1u;
    memset(rejected_secret, 0xa5, sizeof(rejected_secret));
    rejected_secret_len = 0;
    check(adapter->decaps(private_a, bitflipped_ct, sizeof(bitflipped_ct),
                          rejected_secret, sizeof(rejected_secret),
                          &rejected_secret_len, &compute_ns) == PQ_OK,
          "fixed-length bit-flipped ciphertext reaches real decapsulation");
    decaps_calls++;
    check(rejected_secret_len == sizeof(rejected_secret),
          "bit-flipped ciphertext uses fixed-size implicit-rejection output");
    check(CRYPTO_memcmp(sender_secret, rejected_secret,
                        sizeof(sender_secret)) != 0,
          "bit-flip rejection secret differs from encapsulation secret");

    /* Malformed lengths are rejected before liboqs and leave no stale output. */
    memset(rejected_secret, 0xa5, sizeof(rejected_secret));
    rejected_secret_len = 77;
    compute_ns = 77;
    check(adapter->decaps(private_a, wrong_key_ct, sizeof(wrong_key_ct) - 1,
                          rejected_secret, sizeof(rejected_secret),
                          &rejected_secret_len, &compute_ns) == PQ_BAD_KEY,
          "truncated ciphertext is rejected by the adapter");
    check(rejected_secret_len == 0 && compute_ns == 0 &&
              all_zero(rejected_secret, sizeof(rejected_secret)),
          "truncated ciphertext clears result length, timing, and output");
    unsigned char oversized_ct[OQS_KEM_ml_kem_768_length_ciphertext + 1];
    memcpy(oversized_ct, wrong_key_ct, sizeof(wrong_key_ct));
    oversized_ct[sizeof(wrong_key_ct)] = 0;
    memset(rejected_secret, 0xa5, sizeof(rejected_secret));
    rejected_secret_len = 77;
    compute_ns = 77;
    check(adapter->decaps(private_a, oversized_ct, sizeof(oversized_ct),
                          rejected_secret, sizeof(rejected_secret),
                          &rejected_secret_len, &compute_ns) == PQ_BAD_KEY,
          "oversized ciphertext is rejected by the adapter");
    check(rejected_secret_len == 0 && compute_ns == 0 &&
              all_zero(rejected_secret, sizeof(rejected_secret)),
          "oversized ciphertext clears result length, timing, and output");

    /* Insufficient capacities fail before the cryptographic call and clear
     * every byte the caller declared as writable. */
    unsigned char short_ct[OQS_KEM_ml_kem_768_length_ciphertext];
    unsigned char short_secret[OQS_KEM_ml_kem_768_length_shared_secret];
    size_t actual = 99;
    size_t secret_length = 99;
    compute_ns = 99;
    memset(short_ct, 0xa5, sizeof(short_ct));
    memset(short_secret, 0xa5, sizeof(short_secret));
    check(adapter->encaps(public_a, short_ct, sizeof(short_ct) - 1, &actual,
                          short_secret, sizeof(short_secret), &secret_length,
                          &compute_ns) == PQ_INTERNAL,
          "short ciphertext capacity is rejected before encapsulation");
    check(actual == 0 && secret_length == 0 && compute_ns == 0 &&
              all_zero(short_ct, sizeof(short_ct) - 1) &&
              all_zero(short_secret, sizeof(short_secret)),
          "short ciphertext capacity leaves zeroed outputs");
    actual = 99;
    secret_length = 99;
    compute_ns = 99;
    memset(short_ct, 0xa5, sizeof(short_ct));
    memset(short_secret, 0xa5, sizeof(short_secret));
    check(adapter->encaps(public_a, short_ct, sizeof(short_ct), &actual,
                          short_secret, sizeof(short_secret) - 1,
                          &secret_length, &compute_ns) == PQ_INTERNAL,
          "short shared-secret capacity is rejected before encapsulation");
    check(actual == 0 && secret_length == 0 && compute_ns == 0 &&
              all_zero(short_ct, sizeof(short_ct)) &&
              all_zero(short_secret, sizeof(short_secret) - 1),
          "short shared-secret capacity leaves zeroed outputs");
    actual = 99;
    compute_ns = 99;
    memset(rejected_secret, 0xa5, sizeof(rejected_secret));
    check(adapter->decaps(private_a, wrong_key_ct, sizeof(wrong_key_ct),
                          rejected_secret, sizeof(rejected_secret) - 1,
                          &actual, &compute_ns) == PQ_INTERNAL,
          "short decapsulation output capacity is rejected before decapsulation");
    check(actual == 0 && compute_ns == 0 &&
              all_zero(rejected_secret, sizeof(rejected_secret) - 1),
          "short decapsulation capacity leaves zeroed output");

    /* Exact-length key import is enforced before copying. */
    void *bad_key = NULL;
    check(adapter->load_key(public_a_bytes, public_a_len - 1, 0, &bad_key) ==
                  PQ_BAD_KEY &&
              bad_key == NULL,
          "truncated public key is rejected");
    unsigned char oversized_private[OQS_KEM_ml_kem_768_length_secret_key + 1];
    memcpy(oversized_private, private_a_bytes, private_a_len);
    oversized_private[private_a_len] = 0;
    check(adapter->load_key(oversized_private, sizeof(oversized_private), 1,
                            &bad_key) == PQ_BAD_KEY &&
              bad_key == NULL,
          "oversized private key is rejected");

    test_rng_failure(adapter);

    adapter->free_key(public_a);
    adapter->free_key(private_a);
    adapter->free_key(private_b);
    free(public_a_bytes);
    pq_clear_free(private_a_bytes, private_a_len);
    free(public_b_bytes);
    pq_clear_free(private_b_bytes, private_b_len);
    wipe_stack_buffer(wrong_key_ct, sizeof(wrong_key_ct));
    wipe_stack_buffer(bitflipped_ct, sizeof(bitflipped_ct));
    wipe_stack_buffer(oversized_ct, sizeof(oversized_ct));
    wipe_stack_buffer(sender_secret, sizeof(sender_secret));
    wipe_stack_buffer(rejected_secret, sizeof(rejected_secret));
    wipe_stack_buffer(oversized_private, sizeof(oversized_private));
    wipe_stack_buffer(short_ct, sizeof(short_ct));
    wipe_stack_buffer(short_secret, sizeof(short_secret));

    check(skipped == 0, "no test cases were skipped");
    printf("{\"assertions\":%u,\"skipped\":%u,\"keygen_calls\":%u,"
           "\"encaps_calls\":%u,\"decaps_calls\":%u,"
           "\"roundtrips\":%u,\"secret_values_emitted\":false}\n",
           assertions, skipped, keygen_calls, encaps_calls, decaps_calls,
           (unsigned)ROUNDTRIPS);
    return 0;
}
