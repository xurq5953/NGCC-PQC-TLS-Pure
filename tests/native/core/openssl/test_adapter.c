#include "pqfin.h"

#include <openssl/bn.h>
#include <openssl/core_names.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/provider.h>
#include <openssl/x509.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int pq_openssl_test_install_failing_rng(void);

static unsigned assertions;
static unsigned failures;

#define P256_SIG_TEST_MAX 72
static unsigned length_seen[P256_SIG_TEST_MAX + 1];

#define CHECK(label, expression)                                                \
    do {                                                                         \
        ++assertions;                                                            \
        if (!(expression)) {                                                     \
            ++failures;                                                          \
            fprintf(stderr, "FAIL: %s\n", (label));                            \
        }                                                                        \
    } while (0)

#define REQUIRE(label, expression)                                              \
    do {                                                                         \
        CHECK((label), (expression));                                            \
        if (failures != 0)                                                       \
            goto done;                                                           \
    } while (0)

typedef struct {
    unsigned char *bytes;
    size_t len;
} test_bytes;

static test_bytes read_file(const char *path)
{
    test_bytes value = {0};
    FILE *stream = fopen(path, "rb");
    long size;

    if (stream == NULL)
        return value;
    if (fseek(stream, 0, SEEK_END) != 0 || (size = ftell(stream)) <= 0 ||
        fseek(stream, 0, SEEK_SET) != 0) {
        fclose(stream);
        return value;
    }
    value.bytes = malloc((size_t)size);
    if (value.bytes == NULL) {
        fclose(stream);
        return value;
    }
    if (fread(value.bytes, 1, (size_t)size, stream) != (size_t)size) {
        free(value.bytes);
        value.bytes = NULL;
        fclose(stream);
        return value;
    }
    if (fclose(stream) != 0) {
        free(value.bytes);
        value.bytes = NULL;
        return value;
    }
    value.len = (size_t)size;
    return value;
}

static void clear_private(unsigned char *bytes, size_t len)
{
    if (bytes != NULL) {
        OPENSSL_cleanse(bytes, len);
        free(bytes);
    }
}

static int export_public(EVP_PKEY *key, unsigned char **out, size_t *out_len)
{
    int len = i2d_PUBKEY(key, NULL);
    unsigned char *cursor;

    if (len <= 0)
        return 0;
    *out = malloc((size_t)len);
    if (*out == NULL)
        return 0;
    cursor = *out;
    if (i2d_PUBKEY(key, &cursor) != len || cursor != *out + len) {
        free(*out);
        *out = NULL;
        return 0;
    }
    *out_len = (size_t)len;
    return 1;
}

static int export_private(EVP_PKEY *key, unsigned char **out, size_t *out_len)
{
    PKCS8_PRIV_KEY_INFO *info = EVP_PKEY2PKCS8(key);
    int len;
    unsigned char *cursor;

    if (info == NULL)
        return 0;
    len = i2d_PKCS8_PRIV_KEY_INFO(info, NULL);
    if (len <= 0) {
        PKCS8_PRIV_KEY_INFO_free(info);
        return 0;
    }
    *out = malloc((size_t)len);
    if (*out == NULL) {
        PKCS8_PRIV_KEY_INFO_free(info);
        return 0;
    }
    cursor = *out;
    if (i2d_PKCS8_PRIV_KEY_INFO(info, &cursor) != len ||
        cursor != *out + len) {
        clear_private(*out, (size_t)len);
        *out = NULL;
        PKCS8_PRIV_KEY_INFO_free(info);
        return 0;
    }
    *out_len = (size_t)len;
    PKCS8_PRIV_KEY_INFO_free(info);
    return 1;
}

static EVP_PKEY *generate_other_curve(void)
{
    EVP_PKEY_CTX *ctx = EVP_PKEY_CTX_new_from_name(NULL, "EC", NULL);
    EVP_PKEY *key = NULL;

    if (ctx == NULL)
        return NULL;
    if (EVP_PKEY_keygen_init(ctx) != 1 ||
        EVP_PKEY_CTX_set_group_name(ctx, "secp384r1") != 1 ||
        EVP_PKEY_generate(ctx, &key) != 1) {
        EVP_PKEY_free(key);
        key = NULL;
    }
    EVP_PKEY_CTX_free(ctx);
    return key;
}

static int expect_invalid(const pq_adapter *adapter, void *public_key,
                          const unsigned char *message, size_t message_len,
                          const unsigned char *signature, size_t signature_len,
                          const char *label)
{
    int valid = 1;
    uint64_t compute_ns = 0;
    int result = adapter->verify(public_key, message, message_len, signature,
                                 signature_len, &valid, &compute_ns);

    CHECK(label, result == PQ_OK && valid == 0);
    return result == PQ_OK && valid == 0;
}

static int expect_bad_key(const pq_adapter *adapter,
                          const unsigned char *bytes, size_t len,
                          int private_key)
{
    void *key = NULL;
    int result = adapter->load_key(bytes, len, private_key, &key);

    adapter->free_key(key);
    return result == PQ_BAD_KEY && key == NULL;
}

int main(int argc, char **argv)
{
    const pq_adapter *adapter = &pq_openssl_adapter;
    test_bytes ascii = {0};
    test_bytes chinese = {0};
    unsigned char *public_der = NULL;
    unsigned char *private_der = NULL;
    size_t public_len = 0;
    size_t private_len = 0;
    unsigned char *second_public_der = NULL;
    unsigned char *second_private_der = NULL;
    size_t second_public_len = 0;
    size_t second_private_len = 0;
    unsigned char *curve_public_der = NULL;
    unsigned char *curve_private_der = NULL;
    size_t curve_public_len = 0;
    size_t curve_private_len = 0;
    unsigned char *trailing = NULL;
    unsigned char *private_trailing = NULL;
    unsigned char signature[P256_SIG_TEST_MAX];
    unsigned char signature_with_tail[P256_SIG_TEST_MAX + 1];
    unsigned char tampered_message[4096];
    static const unsigned char zero_scalars[] = {
        0x30, 0x06, 0x02, 0x01, 0x00, 0x02, 0x01, 0x00
    };
    void *private_key = NULL;
    void *public_key = NULL;
    void *second_public_key = NULL;
    size_t signature_len = 0;
    uint64_t sign_ns = 0;
    uint64_t verify_ns = 0;
    unsigned distinct_lengths = 0;
    int result;
    int valid;
    int exit_code = 1;

    if (argc != 3) {
        fputs("usage: test_adapter ASCII_GOLDEN_PAYLOAD CHINESE_GOLDEN_PAYLOAD\n",
              stderr);
        return 2;
    }
    ascii = read_file(argv[1]);
    chinese = read_file(argv[2]);
    REQUIRE("both P02 golden payload files are readable and nonempty",
            ascii.bytes != NULL && ascii.len > 0 && chinese.bytes != NULL &&
                chinese.len > 0 && ascii.len <= sizeof(tampered_message));
    REQUIRE("adapter identity and declared capacities are frozen",
            strcmp(adapter->algorithm, "ecdsa") == 0 &&
                strcmp(adapter->parameter, "p256-sha256") == 0 &&
                strcmp(adapter->implementation, "openssl-auto") == 0 &&
                strcmp(adapter->public_format, "ecdsa-p256-spki-der") == 0 &&
                strcmp(adapter->private_format, "ecdsa-p256-pkcs8-der") == 0 &&
                strcmp(adapter->signature_format,
                       "ecdsa-p256-sha256-der") == 0 &&
                adapter->public_capacity == 128 &&
                adapter->private_capacity == 256 &&
                adapter->signature_capacity == P256_SIG_TEST_MAX);
    REQUIRE("project-local EVP default provider initializes",
            adapter->init() == PQ_OK);

    result = adapter->keygen(&public_der, &public_len,
                             &private_der, &private_len);
    REQUIRE("real EVP P-256 key generation succeeds", result == PQ_OK);
    REQUIRE("SPKI/PKCS8 DER actual sizes fit ABI capacity",
            public_len > 0 && public_len < adapter->public_capacity &&
                private_len > 0 && private_len < adapter->private_capacity);
    REQUIRE("SPKI DER imports strictly as P-256 public key",
            adapter->load_key(public_der, public_len, 0, &public_key) == PQ_OK &&
                public_key != NULL);
    REQUIRE("PKCS8 DER imports strictly as P-256 private key",
            adapter->load_key(private_der, private_len, 1, &private_key) ==
                    PQ_OK &&
                private_key != NULL);

    result = adapter->sign(private_key, ascii.bytes, ascii.len, signature,
                           sizeof(signature), &signature_len, &sign_ns);
    REQUIRE("SHA-256 ECDSA signs exact ASCII golden payload",
            result == PQ_OK && signature_len > 0 &&
                signature_len <= sizeof(signature) && sign_ns > 0);
    valid = 0;
    result = adapter->verify(public_key, ascii.bytes, ascii.len, signature,
                             signature_len, &valid, &verify_ns);
    REQUIRE("signature verifies against the original payload bytes",
            result == PQ_OK && valid == 1 && verify_ns > 0);

    for (unsigned i = 0; i < 100; ++i) {
        signature_len = 0;
        sign_ns = 0;
        result = adapter->sign(private_key, ascii.bytes, ascii.len, signature,
                               sizeof(signature), &signature_len, &sign_ns);
        CHECK("100 real ECDSA signatures return actual DER length",
              result == PQ_OK && signature_len > 0 &&
                  signature_len <= sizeof(signature) && sign_ns > 0);
        if (result != PQ_OK || signature_len == 0 ||
            signature_len > sizeof(signature))
            goto done;
        if (signature_len <= P256_SIG_TEST_MAX)
            length_seen[signature_len] = 1;
        valid = 0;
        verify_ns = 0;
        result = adapter->verify(public_key, ascii.bytes, ascii.len, signature,
                                 signature_len, &valid, &verify_ns);
        CHECK("each of 100 batch-equivalent signatures verifies",
              result == PQ_OK && valid == 1 && verify_ns > 0);
        if (result != PQ_OK || valid != 1)
            goto done;
    }
    for (unsigned i = 1; i <= P256_SIG_TEST_MAX; ++i)
        distinct_lengths += length_seen[i] != 0;
    CHECK("random ECDSA signatures demonstrate variable DER lengths",
          distinct_lengths >= 2);
    REQUIRE("last variable-length signature remains within DER bound",
            signature_len <= adapter->signature_capacity);

    signature_len = 0;
    result = adapter->sign(private_key, chinese.bytes, chinese.len, signature,
                           sizeof(signature), &signature_len, &sign_ns);
    REQUIRE("SHA-256 ECDSA signs exact Chinese golden payload bytes",
            result == PQ_OK && signature_len > 0 &&
                signature_len <= adapter->signature_capacity);
    valid = 0;
    result = adapter->verify(public_key, chinese.bytes, chinese.len, signature,
                             signature_len, &valid, &verify_ns);
    REQUIRE("Chinese golden payload signature verifies", result == PQ_OK &&
                valid == 1);

    REQUIRE("second independent P-256 key can be generated",
            adapter->keygen(&second_public_der, &second_public_len,
                            &second_private_der, &second_private_len) == PQ_OK);
    REQUIRE("second independent public key imports",
            adapter->load_key(second_public_der, second_public_len, 0,
                              &second_public_key) == PQ_OK);
    signature_len = 0;
    REQUIRE("fresh signature produced for negative verification cases",
            adapter->sign(private_key, ascii.bytes, ascii.len, signature,
                          sizeof(signature), &signature_len, &sign_ns) == PQ_OK &&
                signature_len > 0);
    memcpy(tampered_message, ascii.bytes, ascii.len);
    tampered_message[0] ^= 1;
    REQUIRE("tampered original bytes are rejected as data, not execution error",
            expect_invalid(adapter, public_key, tampered_message, ascii.len,
                           signature, signature_len,
                           "tampered payload verifies invalid"));
    REQUIRE("wrong P-256 key is rejected as an invalid signature",
            expect_invalid(adapter, second_public_key, ascii.bytes, ascii.len,
                           signature, signature_len,
                           "wrong public key verifies invalid"));
    REQUIRE("empty signature is an ordinary invalid signature",
            expect_invalid(adapter, public_key, ascii.bytes, ascii.len, NULL, 0,
                           "empty signature verifies invalid"));
    REQUIRE("truncated DER signature is an ordinary invalid signature",
            expect_invalid(adapter, public_key, ascii.bytes, ascii.len,
                           signature, signature_len - 1,
                           "truncated signature verifies invalid"));
    memcpy(signature_with_tail, signature, signature_len);
    signature_with_tail[signature_len] = 0;
    REQUIRE("trailing signature bytes are rejected",
            expect_invalid(adapter, public_key, ascii.bytes, ascii.len,
                           signature_with_tail, signature_len + 1,
                           "signature with trailing byte verifies invalid"));
    REQUIRE("malformed DER is classified as invalid signature",
            expect_invalid(adapter, public_key, ascii.bytes, ascii.len,
                           (const unsigned char *)"not-der", 7,
                           "malformed signature verifies invalid"));
    REQUIRE("well-formed DER with out-of-range scalar is invalid",
            expect_invalid(adapter, public_key, ascii.bytes, ascii.len,
                           zero_scalars, sizeof(zero_scalars),
                           "zero ECDSA scalars verify invalid"));

    trailing = malloc(public_len + 1);
    REQUIRE("allocate public-key trailing-byte fixture", trailing != NULL);
    memcpy(trailing, public_der, public_len);
    trailing[public_len] = 0;
    CHECK("public DER trailing bytes are PQ_BAD_KEY",
          expect_bad_key(adapter, trailing, public_len + 1, 0));
    CHECK("truncated public DER is PQ_BAD_KEY",
          expect_bad_key(adapter, public_der, public_len - 1, 0));
    CHECK("public SPKI passed as private PKCS8 is PQ_BAD_KEY",
          expect_bad_key(adapter, public_der, public_len, 1));
    CHECK("private PKCS8 passed as public SPKI is PQ_BAD_KEY",
          expect_bad_key(adapter, private_der, private_len, 0));
    CHECK("truncated private PKCS8 is PQ_BAD_KEY",
          expect_bad_key(adapter, private_der, private_len - 1, 1));
    private_trailing = malloc(private_len + 1);
    REQUIRE("allocate private-key trailing-byte fixture",
            private_trailing != NULL);
    memcpy(private_trailing, private_der, private_len);
    private_trailing[private_len] = 0;
    CHECK("private DER trailing bytes are PQ_BAD_KEY",
          expect_bad_key(adapter, private_trailing, private_len + 1, 1));

    {
        EVP_PKEY *wrong_curve = generate_other_curve();
        int encoded_ok = wrong_curve != NULL &&
                         export_public(wrong_curve, &curve_public_der,
                                       &curve_public_len) &&
                         export_private(wrong_curve, &curve_private_der,
                                        &curve_private_len);
        CHECK("prepare P-384 key fixtures", encoded_ok);
        EVP_PKEY_free(wrong_curve);
        if (!encoded_ok)
            goto done;
    }
    CHECK("wrong-curve SPKI is PQ_BAD_KEY",
          expect_bad_key(adapter, curve_public_der, curve_public_len, 0));
    CHECK("wrong-curve PKCS8 is PQ_BAD_KEY",
          expect_bad_key(adapter, curve_private_der, curve_private_len, 1));

    REQUIRE("test-only failing TEST-RAND installs into private context",
            pq_openssl_test_install_failing_rng() == PQ_OK);
    {
        unsigned char *failed_pub = NULL;
        unsigned char *failed_priv = NULL;
        size_t failed_pub_len = 0;
        size_t failed_priv_len = 0;
        result = adapter->keygen(&failed_pub, &failed_pub_len,
                                 &failed_priv, &failed_priv_len);
        CHECK("real EVP keygen propagates private RNG failure as PQ_INTERNAL",
              result == PQ_INTERNAL && failed_pub == NULL && failed_priv == NULL);
        free(failed_pub);
        clear_private(failed_priv, failed_priv_len);
    }
    exit_code = failures == 0 ? 0 : 1;

done:
    adapter->free_key(second_public_key);
    adapter->free_key(public_key);
    adapter->free_key(private_key);
    free(public_der);
    clear_private(private_der, private_len);
    free(second_public_der);
    clear_private(second_private_der, second_private_len);
    free(curve_public_der);
    clear_private(curve_private_der, curve_private_len);
    free(trailing);
    clear_private(private_trailing, private_len + (private_trailing != NULL));
    free(ascii.bytes);
    free(chinese.bytes);
    printf("{\"status\":\"%s\",\"assertions\":%u,\"skipped\":0,"
           "\"distinct_signature_lengths\":%u}\n",
           failures == 0 ? "PASS" : "FAIL", assertions, distinct_lengths);
    return exit_code;
}
