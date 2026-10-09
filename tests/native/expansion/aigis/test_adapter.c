#define _POSIX_C_SOURCE 200809L
#include "pqfin.h"

#include "api.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

void *pqmagic_checked_malloc(size_t length);
void pqmagic_checked_free(void *pointer);
extern const pq_adapter pq_aigis_adapter;

static unsigned assertions;
static unsigned failures;
static unsigned real_keypairs;
static unsigned real_signatures;

static int check(int condition, const char *label) {
    assertions++;
    if (!condition) {
        failures++;
        fprintf(stderr, "Aigis adapter assertion %u failed: %s\n", assertions,
                label);
        return 0;
    }
    return 1;
}

static int all_zero(const unsigned char *bytes, size_t length) {
    for (size_t i = 0; i < length; i++) {
        if (bytes[i] != 0) {
            return 0;
        }
    }
    return 1;
}

static void exit4_failure_handler(void) { _Exit(4); }

static int expect_invalid(const pq_adapter *adapter, void *public_key,
                          const unsigned char *message, size_t message_len,
                          const unsigned char *signature, size_t signature_len,
                          const char *label) {
    int valid = 1;
    uint64_t compute_ns = UINT64_MAX;
    int result = adapter->verify(public_key, message, message_len, signature,
                                 signature_len, &valid, &compute_ns);
    (void)label;
    return result == PQ_OK && valid == 0;
}

static int expect_bad_key(const pq_adapter *adapter,
                          const unsigned char *bytes, size_t length,
                          int private_key, const char *label) {
    void *key = NULL;
    int result = adapter->load_key(bytes, length, private_key, &key);
    adapter->free_key(key);
    (void)label;
    return result == PQ_BAD_KEY && key == NULL;
}

static int test_allocator_alignment_and_failure(void) {
    void *aligned = pqmagic_checked_malloc(7);
    int aligned_ok = (uintptr_t)aligned % _Alignof(max_align_t) == 0;
    memset(aligned, 0x5a, 7);
    pqmagic_checked_free(aligned);
    if (!check(aligned_ok, "checked allocations satisfy max_align_t alignment")) {
        return 0;
    }

    pid_t child = fork();
    if (!check(child >= 0, "fork isolates checked-allocation overflow")) {
        return 0;
    }
    if (child == 0) {
        (void)pqmagic_checked_malloc(SIZE_MAX);
        _Exit(99);
    }
    int status = 0;
    int waited = waitpid(child, &status, 0) == child;
    return check(waited && WIFEXITED(status) && WEXITSTATUS(status) == 4,
                 "checked-allocation overflow reaches fatal exit 4");
}

int main(void) {
    const pq_adapter *adapter = &pq_aigis_adapter;
    unsigned char *public_bytes = NULL;
    unsigned char *private_bytes = NULL;
    unsigned char *second_public_bytes = NULL;
    unsigned char *second_private_bytes = NULL;
    size_t public_len = 0;
    size_t private_len = 0;
    size_t second_public_len = 0;
    size_t second_private_len = 0;
    void *public_key = NULL;
    void *private_key = NULL;
    void *second_public_key = NULL;
    void *second_private_key = NULL;
    unsigned char signature[SIG_BYTES + 1];
    unsigned char upstream_signature[SIG_BYTES];
    unsigned char context_signature[SIG_BYTES];
    unsigned char trailing_signature[SIG_BYTES + 1];
    unsigned char changed_signature[SIG_BYTES];
    unsigned char changed_public[AIGIS_SIG_PUBLICKEYBYTES];
    unsigned char too_long_message[4097];
    static const unsigned char message[] = {
        0x50, 0x51, 0x46, 0x49, 0x4e, 0x00, 0x76, 0x31, 0xff, 0x10
    };
    unsigned char empty_context_message[sizeof(message) + 2];
    unsigned char nonempty_context_message[sizeof(message) + 3];
    static const unsigned char context = 0x5a;
    size_t actual = 0;
    size_t upstream_actual = 0;
    uint64_t compute_ns = 0;
    int valid = 0;
    int exit_code = 1;

    _Static_assert(AIGIS_SIG_MODE == 2, "test is for frozen MODE2");
    _Static_assert(SIG_PUBLICKEYBYTES == 1312, "public key size drift");
    _Static_assert(SIG_SECRETKEYBYTES == 3376, "private key size drift");
    _Static_assert(SIG_BYTES == 2445, "signature size drift");

#define REQUIRE(label, expression)                 \
    do {                                           \
        if (!check((expression), (label))) {       \
            goto cleanup;                          \
        }                                          \
    } while (0)
#define CHECK(label, expression) ((void)check((expression), (label)))

    REQUIRE("adapter triple is frozen",
            strcmp(adapter->algorithm, "aigis-sig") == 0 &&
                strcmp(adapter->parameter, "mode2-sm3") == 0 &&
                strcmp(adapter->implementation, "pqmagic-ref") == 0);
    REQUIRE("raw key and signature formats are frozen",
            strcmp(adapter->public_format,
                   "pqmagic-aigis-sig2-sm3-raw") == 0 &&
                strcmp(adapter->private_format,
                       "pqmagic-aigis-sig2-sm3-raw") == 0 &&
                strcmp(adapter->signature_format,
                       "pqmagic-aigis-sig2-sm3-raw") == 0);
    REQUIRE("adapter capacities match the frozen upstream MODE2 header",
            adapter->public_capacity == SIG_PUBLICKEYBYTES &&
                adapter->private_capacity == SIG_SECRETKEYBYTES &&
                adapter->signature_capacity == SIG_BYTES);
    REQUIRE("adapter initializes", adapter->init() == PQ_OK);
    pq_set_rng_failure_handler(exit4_failure_handler);

    REQUIRE("real upstream-backed key generation succeeds",
            adapter->keygen(&public_bytes, &public_len, &private_bytes,
                            &private_len) == PQ_OK);
    real_keypairs++;
    REQUIRE("key generation returns exact raw lengths",
            public_bytes != NULL && private_bytes != NULL &&
                public_len == 1312 && private_len == 3376);
    REQUIRE("generated key bytes are not all zero",
            !all_zero(public_bytes, public_len) &&
                !all_zero(private_bytes, private_len));
    REQUIRE("generated raw public key loads",
            adapter->load_key(public_bytes, public_len, 0, &public_key) ==
                PQ_OK);
    REQUIRE("generated raw private key loads",
            adapter->load_key(private_bytes, private_len, 1, &private_key) ==
                PQ_OK);

    CHECK("truncated public key is rejected",
          expect_bad_key(adapter, public_bytes, public_len - 1, 0,
                         "truncated public key is PQ_BAD_KEY"));
    CHECK("oversized public key is rejected",
          expect_bad_key(adapter, public_bytes, public_len + 1, 0,
                         "oversized public key is PQ_BAD_KEY"));
    CHECK("truncated private key is rejected",
          expect_bad_key(adapter, private_bytes, private_len - 1, 1,
                         "truncated private key is PQ_BAD_KEY"));
    CHECK("public bytes cannot be imported as private format",
          expect_bad_key(adapter, public_bytes, public_len, 1,
                         "wrong raw key format is PQ_BAD_KEY"));
    CHECK("null raw key bytes are rejected",
          expect_bad_key(adapter, NULL, public_len, 0,
                         "null key is PQ_BAD_KEY"));
    {
        void *bad_key = NULL;
        int result = adapter->load_key(public_bytes, public_len, -1, &bad_key);
        CHECK("invalid private-key selector is rejected",
              result == PQ_BAD_KEY && bad_key == NULL);
    }

    memset(signature, 0xa5, sizeof(signature));
    actual = 99;
    compute_ns = 99;
    CHECK("insufficient signature capacity fails before signing",
          adapter->sign(private_key, message, sizeof(message), signature,
                        SIG_BYTES - 1, &actual, &compute_ns) == PQ_INTERNAL &&
              actual == 0 && compute_ns == 0 && signature[0] == 0xa5 &&
              signature[SIG_BYTES] == 0xa5);
    actual = 0;
    compute_ns = 0;
    REQUIRE("adapter signs original binary message",
            adapter->sign(private_key, message, sizeof(message), signature,
                          sizeof(signature), &actual, &compute_ns) == PQ_OK);
    real_signatures++;
    REQUIRE("signature length is exactly 2445 and compute time is measured",
            actual == SIG_BYTES && compute_ns > 0 &&
                signature[SIG_BYTES] == 0xa5);

    valid = 0;
    compute_ns = 0;
    REQUIRE("adapter verifies its signature against original bytes",
            adapter->verify(public_key, message, sizeof(message), signature,
                            actual, &valid, &compute_ns) == PQ_OK &&
                valid == 1 && compute_ns > 0);
    REQUIRE("upstream detached API verifies adapter output",
            crypto_sign_verify(signature, actual, message, sizeof(message),
                               NULL, 0, public_bytes) == 0);
    empty_context_message[0] = 0;
    empty_context_message[1] = 0;
    memcpy(empty_context_message + 2, message, sizeof(message));
    REQUIRE("upstream internal verifier accepts exact 00 00 || message",
            crypto_sign_verify_internal(signature, actual,
                                        empty_context_message,
                                        sizeof(empty_context_message),
                                        public_bytes) == 0);

    REQUIRE("direct upstream detached API signs with empty context",
            crypto_sign_signature(upstream_signature, &upstream_actual, message,
                                  sizeof(message), NULL, 0,
                                  private_bytes) == 0);
    real_signatures++;
    REQUIRE("upstream detached signature has exact fixed length",
            upstream_actual == SIG_BYTES);
    valid = 0;
    REQUIRE("adapter verifies signature produced through upstream API",
            adapter->verify(public_key, message, sizeof(message),
                            upstream_signature, upstream_actual, &valid,
                            &compute_ns) == PQ_OK && valid == 1);
    REQUIRE("upstream internal verifier agrees on direct API signature",
            crypto_sign_verify_internal(upstream_signature, upstream_actual,
                                        empty_context_message,
                                        sizeof(empty_context_message),
                                        public_bytes) == 0);

    REQUIRE("upstream API signs a one-byte explicit context",
            crypto_sign_signature(context_signature, &upstream_actual, message,
                                  sizeof(message), &context, 1,
                                  private_bytes) == 0);
    real_signatures++;
    REQUIRE("same explicit context verifies through upstream API",
            crypto_sign_verify(context_signature, upstream_actual, message,
                               sizeof(message), &context, 1, public_bytes) == 0);
    nonempty_context_message[0] = 0;
    nonempty_context_message[1] = 1;
    nonempty_context_message[2] = context;
    memcpy(nonempty_context_message + 3, message, sizeof(message));
    REQUIRE("internal verifier agrees on explicit-context domain bytes",
            crypto_sign_verify_internal(context_signature, upstream_actual,
                                        nonempty_context_message,
                                        sizeof(nonempty_context_message),
                                        public_bytes) == 0);
    CHECK("adapter empty-context verification rejects a contextual signature",
          expect_invalid(adapter, public_key, message, sizeof(message),
                         context_signature, upstream_actual,
                         "contextual signature is invalid under empty context"));

    {
        unsigned char changed_message[sizeof(message)];
        memcpy(changed_message, message, sizeof(message));
        changed_message[0] ^= 0x80;
        CHECK("modified message is ordinary invalid signature data",
              expect_invalid(adapter, public_key, changed_message,
                             sizeof(changed_message), signature, SIG_BYTES,
                             "modified message verifies invalid"));
    }
    memcpy(changed_signature, signature, sizeof(changed_signature));
    changed_signature[17] ^= 1;
    CHECK("same-length signature mutation is ordinary invalid data",
          expect_invalid(adapter, public_key, message, sizeof(message),
                         changed_signature, SIG_BYTES,
                         "mutated signature verifies invalid"));
    CHECK("truncated signature is invalid",
          expect_invalid(adapter, public_key, message, sizeof(message),
                         signature, SIG_BYTES - 1,
                         "truncated signature verifies invalid"));
    CHECK("empty signature is invalid",
          expect_invalid(adapter, public_key, message, sizeof(message), NULL, 0,
                         "empty signature verifies invalid"));
    memcpy(trailing_signature, signature, SIG_BYTES);
    trailing_signature[SIG_BYTES] = 0;
    REQUIRE("frozen upstream API accepts a suffix because it only checks "
            "minimum length",
            crypto_sign_verify(trailing_signature, SIG_BYTES + 1, message,
                               sizeof(message), NULL, 0, public_bytes) == 0);
    CHECK("signature with trailing byte is rejected before upstream verifier",
          expect_invalid(adapter, public_key, message, sizeof(message),
                         trailing_signature, SIG_BYTES + 1,
                         "trailing signature verifies invalid"));
    CHECK("null signature is invalid even with exact reported length",
          expect_invalid(adapter, public_key, message, sizeof(message), NULL,
                         SIG_BYTES, "null signature verifies invalid"));
    {
        int result = adapter->verify(public_key, message, sizeof(message),
                                     signature, SIG_BYTES, NULL, &compute_ns);
        CHECK("null valid output is an adapter error", result == PQ_INTERNAL);
    }
    {
        int result = adapter->verify(public_key, message, sizeof(message),
                                     signature, SIG_BYTES, &valid, NULL);
        CHECK("null timer output is an adapter error", result == PQ_INTERNAL);
    }

    REQUIRE("second independent raw keypair can be generated",
            adapter->keygen(&second_public_bytes, &second_public_len,
                            &second_private_bytes, &second_private_len) ==
                PQ_OK);
    real_keypairs++;
    REQUIRE("independent keypair differs from first generated key",
            second_public_len == public_len &&
                memcmp(second_public_bytes, public_bytes, public_len) != 0);
    REQUIRE("second public key imports",
            adapter->load_key(second_public_bytes, second_public_len, 0,
                              &second_public_key) == PQ_OK);
    REQUIRE("second private key imports",
            adapter->load_key(second_private_bytes, second_private_len, 1,
                              &second_private_key) == PQ_OK);
    CHECK("wrong public key makes the signature invalid",
          expect_invalid(adapter, second_public_key, message, sizeof(message),
                         signature, SIG_BYTES,
                         "wrong public key verifies invalid"));
    actual = 0;
    REQUIRE("second private key produces a real signature",
            adapter->sign(second_private_key, message, sizeof(message),
                          changed_signature, sizeof(changed_signature), &actual,
                          &compute_ns) == PQ_OK);
    real_signatures++;
    CHECK("signature from another private key fails with first public key",
          expect_invalid(adapter, public_key, message, sizeof(message),
                         changed_signature, actual,
                         "wrong private key signature verifies invalid"));
    CHECK("public key cannot be used for signing",
          adapter->sign(public_key, message, sizeof(message), signature,
                        sizeof(signature), &actual, &compute_ns) == PQ_BAD_KEY);
    CHECK("private key cannot be used for verification",
          adapter->verify(private_key, message, sizeof(message), signature,
                          SIG_BYTES, &valid, &compute_ns) == PQ_BAD_KEY);

    memcpy(changed_public, public_bytes, sizeof(changed_public));
    changed_public[0] ^= 1;
    {
        void *corrupted_public = NULL;
        REQUIRE("same-size raw public bytes load without invented structure",
                adapter->load_key(changed_public, sizeof(changed_public), 0,
                                  &corrupted_public) == PQ_OK);
        CHECK("corrupted raw public key cannot validate the signature",
              expect_invalid(adapter, corrupted_public, message,
                             sizeof(message), signature, SIG_BYTES,
                             "corrupted public key verifies invalid"));
        adapter->free_key(corrupted_public);
    }

    {
        unsigned char empty_signature[SIG_BYTES];
        size_t empty_actual = 0;
        REQUIRE("empty original message signs with a null data pointer",
                adapter->sign(private_key, NULL, 0, empty_signature,
                              sizeof(empty_signature), &empty_actual,
                              &compute_ns) == PQ_OK);
        real_signatures++;
        REQUIRE("empty original message verifies with a null data pointer",
                adapter->verify(public_key, NULL, 0, empty_signature,
                                empty_actual, &valid, &compute_ns) == PQ_OK &&
                    valid == 1);
    }

    memset(too_long_message, 0x42, sizeof(too_long_message));
    actual = 8;
    compute_ns = 8;
    CHECK("over-limit payload is rejected before signing",
          adapter->sign(private_key, too_long_message, sizeof(too_long_message),
                        signature, sizeof(signature), &actual, &compute_ns) ==
                  PQ_LIMIT &&
              actual == 0 && compute_ns == 0);
    valid = 1;
    compute_ns = 8;
    CHECK("over-limit payload is an execution limit, not invalid signature",
          adapter->verify(public_key, too_long_message,
                          sizeof(too_long_message), signature, SIG_BYTES,
                          &valid, &compute_ns) == PQ_LIMIT &&
              valid == 0 && compute_ns == 0);
    CHECK("null nonempty signing message is rejected",
          adapter->sign(private_key, NULL, sizeof(message), signature,
                        sizeof(signature), &actual, &compute_ns) == PQ_INTERNAL);
    CHECK("null nonempty verification message is rejected",
          adapter->verify(public_key, NULL, sizeof(message), signature,
                          SIG_BYTES, &valid, &compute_ns) == PQ_INTERNAL);

    for (unsigned i = 0; i < 8; i++) {
        unsigned char batch_message[64];
        size_t batch_actual = 0;
        for (size_t j = 0; j < sizeof(batch_message); j++) {
            batch_message[j] = (unsigned char)(i * 29u + j * 17u);
        }
        REQUIRE("representative batch payload signs",
                adapter->sign(private_key, batch_message, sizeof(batch_message),
                              signature, sizeof(signature), &batch_actual,
                              &compute_ns) == PQ_OK);
        real_signatures++;
        valid = 0;
        REQUIRE("representative batch signature verifies",
                adapter->verify(public_key, batch_message,
                                sizeof(batch_message), signature, batch_actual,
                                &valid, &compute_ns) == PQ_OK && valid == 1);
    }

    REQUIRE("checked allocator alignment and overflow behavior pass",
            test_allocator_alignment_and_failure());

    exit_code = failures == 0 ? 0 : 1;

cleanup:
    adapter->free_key(second_public_key);
    adapter->free_key(second_private_key);
    adapter->free_key(public_key);
    adapter->free_key(private_key);
    free(public_bytes);
    pq_clear_free(private_bytes, private_len);
    free(second_public_bytes);
    pq_clear_free(second_private_bytes, second_private_len);
    printf("{\"status\":\"%s\",\"assertions\":%u,\"skipped\":0,"
           "\"real_keypairs\":%u,\"real_signatures\":%u}\n",
           failures == 0 ? "PASS" : "FAIL", assertions, real_keypairs,
           real_signatures);
#undef REQUIRE
#undef CHECK
    return exit_code;
}
