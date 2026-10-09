#define _POSIX_C_SOURCE 200809L
#include "pqfin.h"

#include <openssl/rand.h>
#include <oqs/oqs.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static unsigned assertions;
static int fail_rand_bytes;

int __real_RAND_bytes(unsigned char *buffer, int length);

int __wrap_RAND_bytes(unsigned char *buffer, int length) {
    if (fail_rand_bytes) {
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
        fprintf(stderr, "liboqs adapter assertion %u failed: %s\n", assertions,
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

static void test_rng_failure_handler(void) {
    pid_t child = fork();
    check(child >= 0, "fork isolates injected RNG failure");
    if (child == 0) {
        fail_rand_bytes = 1;
        unsigned char *pub = NULL;
        unsigned char *priv = NULL;
        size_t pub_len = 0;
        size_t priv_len = 0;
        (void)pq_liboqs_adapter.keygen(&pub, &pub_len, &priv, &priv_len);
        _Exit(99); /* The failure handler must be non-returning. */
    }
    int status = 0;
    check(waitpid(child, &status, 0) == child, "wait for RNG failure child");
    check(WIFEXITED(status) && WEXITSTATUS(status) == 4,
          "RAND_bytes failure reaches native internal-error handler");
}

int main(void) {
    const pq_adapter *adapter = &pq_liboqs_adapter;
    check(strcmp(adapter->algorithm, "ml-dsa") == 0, "algorithm id");
    check(strcmp(adapter->parameter, "65") == 0, "parameter id");
    check(strcmp(adapter->implementation, "liboqs-auto") == 0,
          "implementation id");
    check(strcmp(adapter->public_format, "liboqs-raw") == 0 &&
              strcmp(adapter->private_format, "liboqs-raw") == 0 &&
              strcmp(adapter->signature_format, "liboqs-raw") == 0,
          "raw key/signature formats");
    check(adapter->public_capacity ==
              OQS_SIG_ml_dsa_65_length_public_key,
          "public capacity matches frozen header");
    check(adapter->private_capacity ==
              OQS_SIG_ml_dsa_65_length_secret_key,
          "private capacity matches frozen header");
    check(adapter->signature_capacity ==
              OQS_SIG_ml_dsa_65_length_signature,
          "signature capacity matches frozen header");
    check(adapter->init() == PQ_OK, "adapter initializes locked ML-DSA-65");
    pq_set_rng_failure_handler(rng_failure_exit4);

    unsigned char *public_bytes = NULL;
    unsigned char *private_bytes = NULL;
    size_t public_len = 0;
    size_t private_len = 0;
    check(adapter->keygen(&public_bytes, &public_len, &private_bytes,
                          &private_len) == PQ_OK,
          "real liboqs key generation");
    check(public_bytes != NULL && public_len == adapter->public_capacity,
          "keygen public size");
    check(private_bytes != NULL && private_len == adapter->private_capacity,
          "keygen private size");
    check(!all_zero(public_bytes, public_len), "public key contains generated data");
    check(!all_zero(private_bytes, private_len), "private key contains generated data");

    void *private_key = NULL;
    void *public_key = NULL;
    check(adapter->load_key(private_bytes, private_len, 1, &private_key) == PQ_OK,
          "import exact-length private key");
    check(adapter->load_key(public_bytes, public_len, 0, &public_key) == PQ_OK,
          "import exact-length public key");
    void *bad_key = NULL;
    check(adapter->load_key(private_bytes, private_len - 1, 1, &bad_key) ==
              PQ_BAD_KEY &&
              bad_key == NULL,
          "reject truncated private key");
    check(adapter->load_key(public_bytes, public_len + 1, 0, &bad_key) ==
              PQ_BAD_KEY &&
              bad_key == NULL,
          "reject oversized public key");

    unsigned char *signature = malloc(adapter->signature_capacity + 1);
    check(signature != NULL, "allocate bounded signature workspace");
    size_t actual = 0;
    uint64_t sign_ns = 0;
    uint64_t verify_ns = 0;
    int valid = 0;
    static const unsigned char original[] = "PQFIN native ML-DSA-65 test";
    check(adapter->sign(private_key, original, sizeof(original) - 1, signature,
                        adapter->signature_capacity, &actual, &sign_ns) == PQ_OK,
          "real ML-DSA sign call");
    check(actual > 0 && actual <= adapter->signature_capacity,
          "sign reports positive actual length within capacity");
    check(sign_ns > 0, "sign compute time measured");
    check(adapter->verify(public_key, original, sizeof(original) - 1, signature,
                          actual, &valid, &verify_ns) == PQ_OK &&
              valid == 1,
          "matching signature verifies");
    check(verify_ns > 0, "verify compute time measured");

    unsigned char changed[sizeof(original) - 1];
    memcpy(changed, original, sizeof(changed));
    changed[0] ^= 1;
    valid = 1;
    check(adapter->verify(public_key, changed, sizeof(changed), signature, actual,
                          &valid, &verify_ns) == PQ_OK &&
              valid == 0,
          "modified message is a normal invalid-signature result");
    valid = 1;
    check(adapter->verify(public_key, original, sizeof(original) - 1, signature,
                          actual - 1, &valid, &verify_ns) == PQ_OK &&
              valid == 0,
          "truncated signature is invalid data");
    valid = 1;
    check(adapter->verify(public_key, original, sizeof(original) - 1, NULL, 0,
                          &valid, &verify_ns) == PQ_OK &&
              valid == 0,
          "empty signature is invalid data");
    valid = 1;
    check(adapter->verify(public_key, original, sizeof(original) - 1, signature,
                          adapter->signature_capacity + 1, &valid,
                          &verify_ns) == PQ_OK &&
              valid == 0,
          "oversized signature is rejected before OQS decoding");

    void *second_private = NULL;
    void *second_public = NULL;
    unsigned char *second_public_bytes = NULL;
    unsigned char *second_private_bytes = NULL;
    size_t second_public_len = 0;
    size_t second_private_len = 0;
    check(adapter->keygen(&second_public_bytes, &second_public_len,
                          &second_private_bytes, &second_private_len) == PQ_OK,
          "generate independent key pair");
    check(adapter->load_key(second_public_bytes, second_public_len, 0,
                            &second_public) == PQ_OK,
          "load independent public key");
    valid = 1;
    check(adapter->verify(second_public, original, sizeof(original) - 1,
                          signature, actual, &valid, &verify_ns) == PQ_OK &&
              valid == 0,
          "wrong public key is a normal invalid-signature result");

    check(adapter->sign(public_key, original, sizeof(original) - 1, signature,
                        adapter->signature_capacity, &actual, &sign_ns) ==
              PQ_BAD_KEY,
          "public key cannot sign");
    check(adapter->verify(private_key, original, sizeof(original) - 1, signature,
                          adapter->signature_capacity, &valid, &verify_ns) ==
              PQ_BAD_KEY,
          "private key cannot verify");
    check(adapter->sign(private_key, original, sizeof(original) - 1, signature,
                        adapter->signature_capacity - 1, &actual, &sign_ns) ==
              PQ_INTERNAL &&
              actual == 0 && sign_ns == 0,
          "insufficient output capacity fails closed before signing");

    static const unsigned char empty_message = 0;
    check(adapter->sign(private_key, &empty_message, 0, signature,
                        adapter->signature_capacity, &actual, &sign_ns) == PQ_OK,
          "empty original message can be signed");
    valid = 0;
    check(adapter->verify(public_key, &empty_message, 0, signature, actual,
                          &valid, &verify_ns) == PQ_OK &&
              valid == 1,
          "empty original message verifies with empty context");

    for (unsigned i = 0; i < 100; i++) {
        unsigned char message[64];
        for (size_t j = 0; j < sizeof(message); j++) {
            message[j] = (unsigned char)(i * 37u + (unsigned)j * 13u);
        }
        actual = 0;
        sign_ns = 0;
        check(adapter->sign(private_key, message, sizeof(message), signature,
                            adapter->signature_capacity, &actual, &sign_ns) ==
                  PQ_OK,
              "100-message batch sign succeeds");
        check(actual > 0 && actual <= adapter->signature_capacity,
              "100-message actual size stays within capacity");
        valid = 0;
        check(adapter->verify(public_key, message, sizeof(message), signature,
                              actual, &valid, &verify_ns) == PQ_OK &&
                  valid == 1,
              "100-message batch signature verifies");
        message[0] ^= 1;
        valid = 1;
        check(adapter->verify(public_key, message, sizeof(message), signature,
                              actual, &valid, &verify_ns) == PQ_OK &&
                  valid == 0,
              "100-message batch mutation rejects without execution failure");
    }

    test_rng_failure_handler();

    adapter->free_key(second_public);
    adapter->free_key(second_private);
    adapter->free_key(public_key);
    adapter->free_key(private_key);
    OQS_MEM_cleanse(public_bytes, public_len);
    free(public_bytes);
    OQS_MEM_cleanse(private_bytes, private_len);
    free(private_bytes);
    OQS_MEM_cleanse(second_public_bytes, second_public_len);
    free(second_public_bytes);
    OQS_MEM_cleanse(second_private_bytes, second_private_len);
    free(second_private_bytes);
    OQS_MEM_cleanse(signature, adapter->signature_capacity + 1);
    free(signature);

    printf("{\"assertions\":%u,\"skipped\":0,\"real_signatures\":102,"
           "\"mutated_rejections\":101}\n",
           assertions);
    return 0;
}
