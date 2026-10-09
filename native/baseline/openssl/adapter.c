#define OPENSSL_API_COMPAT 0x30000000L

#include "pqfin.h"

#include <limits.h>
#include <openssl/bn.h>
#include <openssl/core_names.h>
#include <openssl/crypto.h>
#include <openssl/ec.h>
#include <openssl/err.h>
#include <openssl/evp.h>
#include <openssl/objects.h>
#include <openssl/provider.h>
#include <openssl/rand.h>
#include <openssl/x509.h>
#include <stdlib.h>
#include <string.h>

#define P256_PUBLIC_CAPACITY 128u
#define P256_PRIVATE_CAPACITY 256u
#define P256_SIGNATURE_CAPACITY 72u

static OSSL_LIB_CTX *openssl_context;
static OSSL_PROVIDER *default_provider;

static int has_malloc_error(void)
{
    unsigned long error;
    int allocation_failure = 0;

    while ((error = ERR_get_error()) != 0) {
        if (ERR_GET_REASON(error) == ERR_GET_REASON(ERR_R_MALLOC_FAILURE))
            allocation_failure = 1;
    }
    return allocation_failure;
}

static int digest_sign_init(EVP_MD_CTX *ctx, EVP_PKEY *key)
{
    return EVP_DigestSignInit_ex(ctx, NULL, "SHA256", openssl_context, NULL,
                                 key, NULL) == 1;
}

static int digest_verify_init(EVP_MD_CTX *ctx, EVP_PKEY *key)
{
    return EVP_DigestVerifyInit_ex(ctx, NULL, "SHA256", openssl_context, NULL,
                                   key, NULL) == 1;
}

static int is_p256_key(EVP_PKEY *key, int private_key)
{
    EVP_PKEY_CTX *check = NULL;
    char group[80];
    size_t group_len = 0;
    int result = 0;
    int checked;
    int allocation_failure;

    if (key == NULL || EVP_PKEY_is_a(key, "EC") != 1 ||
        EVP_PKEY_get_bits(key) != 256 ||
        EVP_PKEY_get_group_name(key, group, sizeof(group), &group_len) != 1 ||
        group_len == 0 || group_len >= sizeof(group) ||
        OBJ_txt2nid(group) != NID_X9_62_prime256v1)
        return 0;

    check = EVP_PKEY_CTX_new_from_pkey(openssl_context, key, NULL);
    if (check == NULL)
        return -1;
    ERR_clear_error();
    checked = private_key ? EVP_PKEY_private_check(check)
                          : EVP_PKEY_public_check(check);
    allocation_failure = has_malloc_error();
    if (checked == 1)
        result = 1;
    else if (checked < 0 || allocation_failure)
        result = -1;
    EVP_PKEY_CTX_free(check);
    return result;
}

static int openssl_init(void)
{
    OSSL_LIB_CTX *context;
    OSSL_PROVIDER *provider;

    if (openssl_context != NULL && default_provider != NULL)
        return PQ_OK;

    context = OSSL_LIB_CTX_new();
    if (context == NULL)
        return PQ_INTERNAL;
    provider = OSSL_PROVIDER_load(context, "default");
    if (provider == NULL) {
        OSSL_LIB_CTX_free(context);
        return PQ_INTERNAL;
    }
    openssl_context = context;
    default_provider = provider;
    return PQ_OK;
}

static int encode_public(EVP_PKEY *key, unsigned char **out, size_t *out_len)
{
    unsigned char *buffer = NULL;
    unsigned char *cursor;
    int needed;
    int written;

    needed = i2d_PUBKEY(key, NULL);
    if (needed <= 0 || (size_t)needed > P256_PUBLIC_CAPACITY)
        return PQ_INTERNAL;
    buffer = malloc((size_t)needed);
    if (buffer == NULL)
        return PQ_INTERNAL;
    cursor = buffer;
    written = i2d_PUBKEY(key, &cursor);
    if (written != needed || cursor != buffer + needed) {
        free(buffer);
        return PQ_INTERNAL;
    }
    *out = buffer;
    *out_len = (size_t)needed;
    return PQ_OK;
}

static int encode_private(EVP_PKEY *key, unsigned char **out, size_t *out_len)
{
    PKCS8_PRIV_KEY_INFO *info = NULL;
    unsigned char *buffer = NULL;
    unsigned char *cursor;
    int needed;
    int written;
    int result = PQ_INTERNAL;

    info = EVP_PKEY2PKCS8(key);
    if (info == NULL)
        return PQ_INTERNAL;
    needed = i2d_PKCS8_PRIV_KEY_INFO(info, NULL);
    if (needed <= 0 || (size_t)needed > P256_PRIVATE_CAPACITY)
        goto done;
    buffer = malloc((size_t)needed);
    if (buffer == NULL)
        goto done;
    cursor = buffer;
    written = i2d_PKCS8_PRIV_KEY_INFO(info, &cursor);
    if (written != needed || cursor != buffer + needed)
        goto done;
    *out = buffer;
    *out_len = (size_t)needed;
    buffer = NULL;
    result = PQ_OK;

done:
    if (buffer != NULL) {
        OPENSSL_cleanse(buffer, needed > 0 ? (size_t)needed : 0);
        free(buffer);
    }
    PKCS8_PRIV_KEY_INFO_free(info);
    return result;
}

static int openssl_keygen(unsigned char **pub, size_t *pub_len,
                          unsigned char **priv, size_t *priv_len)
{
    EVP_PKEY_CTX *ctx = NULL;
    EVP_PKEY *key = NULL;
    int result = PQ_INTERNAL;

    if (pub == NULL || pub_len == NULL || priv == NULL || priv_len == NULL)
        return PQ_INTERNAL;
    *pub = NULL;
    *pub_len = 0;
    *priv = NULL;
    *priv_len = 0;
    if (openssl_context == NULL || default_provider == NULL)
        return PQ_INTERNAL;

    ctx = EVP_PKEY_CTX_new_from_name(openssl_context, "EC", NULL);
    if (ctx == NULL)
        goto done;
    if (EVP_PKEY_keygen_init(ctx) != 1 ||
        EVP_PKEY_CTX_set_group_name(ctx, "prime256v1") != 1 ||
        EVP_PKEY_generate(ctx, &key) != 1)
        goto done;
    if (is_p256_key(key, 1) != 1)
        goto done;

    result = encode_public(key, pub, pub_len);
    if (result != PQ_OK)
        goto done;
    result = encode_private(key, priv, priv_len);
    if (result != PQ_OK) {
        free(*pub);
        *pub = NULL;
        *pub_len = 0;
        goto done;
    }
    if (*pub_len == 0 || *priv_len == 0 ||
        *pub_len > P256_PUBLIC_CAPACITY ||
        *priv_len > P256_PRIVATE_CAPACITY) {
        OPENSSL_cleanse(*priv, *priv_len);
        free(*priv);
        free(*pub);
        *pub = NULL;
        *priv = NULL;
        *pub_len = 0;
        *priv_len = 0;
        result = PQ_INTERNAL;
    }

done:
    EVP_PKEY_free(key);
    EVP_PKEY_CTX_free(ctx);
    return result;
}

static int openssl_load_key(const unsigned char *bytes, size_t len,
                            int private_key, void **out)
{
    const unsigned char *cursor;
    EVP_PKEY *key = NULL;
    PKCS8_PRIV_KEY_INFO *info = NULL;
    int check;
    int result = PQ_BAD_KEY;

    if (out == NULL)
        return PQ_BAD_KEY;
    *out = NULL;
    if (bytes == NULL || len == 0 || len > LONG_MAX ||
        (private_key != 0 && private_key != 1))
        return PQ_BAD_KEY;
    if (openssl_context == NULL || default_provider == NULL)
        return PQ_INTERNAL;

    cursor = bytes;
    ERR_clear_error();
    if (private_key) {
        info = d2i_PKCS8_PRIV_KEY_INFO(NULL, &cursor, (long)len);
        if (info == NULL || cursor != bytes + len) {
            result = has_malloc_error() ? PQ_INTERNAL : PQ_BAD_KEY;
            goto done;
        }
        key = EVP_PKCS82PKEY_ex(info, openssl_context, NULL);
    } else {
        key = d2i_PUBKEY_ex(NULL, &cursor, (long)len, openssl_context, NULL);
    }
    if (key == NULL || cursor != bytes + len) {
        result = has_malloc_error() ? PQ_INTERNAL : PQ_BAD_KEY;
        goto done;
    }

    check = is_p256_key(key, private_key);
    if (check != 1) {
        result = check < 0 ? PQ_INTERNAL : PQ_BAD_KEY;
        goto done;
    }
    *out = key;
    key = NULL;
    result = PQ_OK;

done:
    EVP_PKEY_free(key);
    PKCS8_PRIV_KEY_INFO_free(info);
    ERR_clear_error();
    return result;
}

static void openssl_free_key(void *key)
{
    EVP_PKEY_free((EVP_PKEY *)key);
}

static int openssl_sign(void *opaque_key, const unsigned char *message,
                        size_t message_len, unsigned char *signature,
                        size_t capacity, size_t *actual, uint64_t *compute_ns)
{
    EVP_PKEY *key = (EVP_PKEY *)opaque_key;
    EVP_MD_CTX *ctx = NULL;
    uint64_t started;
    size_t signature_len = capacity;
    int result = PQ_INTERNAL;
    int ret;
    int key_check;

    if (actual != NULL)
        *actual = 0;
    if (compute_ns != NULL)
        *compute_ns = 0;
    if (key == NULL || signature == NULL || actual == NULL ||
        compute_ns == NULL || capacity < P256_SIGNATURE_CAPACITY ||
        (message == NULL && message_len != 0))
        return key == NULL ? PQ_BAD_KEY : PQ_INTERNAL;
    if (openssl_context == NULL || default_provider == NULL)
        return PQ_INTERNAL;
    key_check = is_p256_key(key, 1);
    if (key_check != 1)
        return key_check < 0 ? PQ_INTERNAL : PQ_BAD_KEY;

    ctx = EVP_MD_CTX_new();
    if (ctx == NULL)
        return PQ_INTERNAL;
    if (!digest_sign_init(ctx, key))
        goto done;

    started = pq_clock_ns();
    if (EVP_DigestSignUpdate(ctx, message, message_len) != 1)
        goto done;
    ret = EVP_DigestSignFinal(ctx, signature, &signature_len);
    *compute_ns = pq_clock_ns() - started;
    if (ret != 1 || signature_len == 0 || signature_len > capacity ||
        signature_len > P256_SIGNATURE_CAPACITY)
        goto done;
    *actual = signature_len;
    result = PQ_OK;

done:
    EVP_MD_CTX_free(ctx);
    if (result != PQ_OK) {
        OPENSSL_cleanse(signature, capacity);
        *actual = 0;
    }
    ERR_clear_error();
    return result;
}

static int parse_signature(EVP_PKEY *key, const unsigned char *signature,
                           size_t signature_len, int *well_formed)
{
    const unsigned char *cursor;
    ECDSA_SIG *parsed = NULL;
    BIGNUM *order = NULL;
    const BIGNUM *r;
    const BIGNUM *s;
    unsigned char canonical[P256_SIGNATURE_CAPACITY];
    unsigned char *canonical_cursor = canonical;
    int encoded_len;
    int result = PQ_OK;

    *well_formed = 0;
    if (signature == NULL || signature_len == 0 ||
        signature_len > P256_SIGNATURE_CAPACITY || signature_len > LONG_MAX)
        return PQ_OK;
    cursor = signature;
    ERR_clear_error();
    parsed = d2i_ECDSA_SIG(NULL, &cursor, (long)signature_len);
    if (parsed == NULL || cursor != signature + signature_len) {
        result = has_malloc_error() ? PQ_INTERNAL : PQ_OK;
        goto done;
    }
    encoded_len = i2d_ECDSA_SIG(parsed, NULL);
    if (encoded_len <= 0 || (size_t)encoded_len != signature_len) {
        result = has_malloc_error() ? PQ_INTERNAL : PQ_OK;
        goto done;
    }
    if (i2d_ECDSA_SIG(parsed, &canonical_cursor) != encoded_len ||
        canonical_cursor != canonical + encoded_len ||
        memcmp(canonical, signature, signature_len) != 0) {
        result = has_malloc_error() ? PQ_INTERNAL : PQ_OK;
        goto done;
    }
    ECDSA_SIG_get0(parsed, &r, &s);
    if (r == NULL || s == NULL || BN_is_negative(r) || BN_is_negative(s) ||
        BN_is_zero(r) || BN_is_zero(s))
        goto done;
    if (EVP_PKEY_get_bn_param(key, OSSL_PKEY_PARAM_EC_ORDER, &order) != 1) {
        result = has_malloc_error() ? PQ_INTERNAL : PQ_INTERNAL;
        goto done;
    }
    if (BN_cmp(r, order) >= 0 || BN_cmp(s, order) >= 0)
        goto done;
    *well_formed = 1;

done:
    BN_free(order);
    ECDSA_SIG_free(parsed);
    ERR_clear_error();
    return result;
}

static int openssl_verify(void *opaque_key, const unsigned char *message,
                          size_t message_len, const unsigned char *signature,
                          size_t signature_len, int *valid,
                          uint64_t *compute_ns)
{
    EVP_PKEY *key = (EVP_PKEY *)opaque_key;
    EVP_MD_CTX *ctx = NULL;
    uint64_t started;
    int well_formed = 0;
    int ret;
    int result;
    int key_check;

    if (valid != NULL)
        *valid = 0;
    if (compute_ns != NULL)
        *compute_ns = 0;
    if (key == NULL)
        return PQ_BAD_KEY;
    if (valid == NULL || compute_ns == NULL ||
        (message == NULL && message_len != 0))
        return PQ_INTERNAL;
    if (openssl_context == NULL || default_provider == NULL)
        return PQ_INTERNAL;
    key_check = is_p256_key(key, 0);
    if (key_check != 1)
        return key_check < 0 ? PQ_INTERNAL : PQ_BAD_KEY;

    result = parse_signature(key, signature, signature_len, &well_formed);
    if (result != PQ_OK || !well_formed)
        return result;

    ctx = EVP_MD_CTX_new();
    if (ctx == NULL)
        return PQ_INTERNAL;
    if (!digest_verify_init(ctx, key)) {
        EVP_MD_CTX_free(ctx);
        ERR_clear_error();
        return PQ_INTERNAL;
    }

    started = pq_clock_ns();
    if (EVP_DigestVerifyUpdate(ctx, message, message_len) != 1) {
        result = PQ_INTERNAL;
    } else {
        ret = EVP_DigestVerifyFinal(ctx, signature, signature_len);
        *compute_ns = pq_clock_ns() - started;
        if (ret == 1) {
            *valid = 1;
            result = PQ_OK;
        } else if (ret == 0) {
            *valid = 0;
            result = PQ_OK;
        } else {
            result = PQ_INTERNAL;
        }
    }
    EVP_MD_CTX_free(ctx);
    ERR_clear_error();
    return result;
}

const pq_adapter pq_openssl_adapter = {
    .algorithm = "ecdsa",
    .parameter = "p256-sha256",
    .implementation = "openssl-auto",
    .public_format = "ecdsa-p256-spki-der",
    .private_format = "ecdsa-p256-pkcs8-der",
    .signature_format = "ecdsa-p256-sha256-der",
    .public_capacity = P256_PUBLIC_CAPACITY,
    .private_capacity = P256_PRIVATE_CAPACITY,
    .signature_capacity = P256_SIGNATURE_CAPACITY,
    .init = openssl_init,
    .keygen = openssl_keygen,
    .load_key = openssl_load_key,
    .free_key = openssl_free_key,
    .sign = openssl_sign,
    .verify = openssl_verify,
};

#ifdef PQFIN_TESTING
/* TEST-RAND is intentionally confined to the test-only build. It has no
 * generated entropy by default, so an adapter operation requiring randomness
 * must fail through OpenSSL's actual private RNG path. */
int pq_openssl_test_install_failing_rng(void)
{
    EVP_RAND *test_rand = NULL;
    EVP_RAND *drbg_rand = NULL;
    EVP_RAND_CTX *parent = NULL;
    EVP_RAND_CTX *private_drbg = NULL;
    unsigned int strength = 256;
    unsigned int reseed_requests = 1;
    unsigned char entropy[64] = {0};
    unsigned char nonce[32] = {0};
    unsigned char insufficient_entropy = 1;
    char digest[] = "SHA256";
    OSSL_PARAM parent_params[4];
    OSSL_PARAM drbg_params[2];
    OSSL_PARAM instantiate_params[2];
    unsigned char probe[32] = {0};
    int result = PQ_INTERNAL;

    if (openssl_context == NULL || default_provider == NULL)
        return PQ_INTERNAL;
    test_rand = EVP_RAND_fetch(openssl_context, "TEST-RAND", NULL);
    if (test_rand == NULL)
        goto done;
    parent = EVP_RAND_CTX_new(test_rand, NULL);
    if (parent == NULL)
        goto done;
    parent_params[0] =
        OSSL_PARAM_construct_uint(OSSL_RAND_PARAM_STRENGTH, &strength);
    parent_params[1] = OSSL_PARAM_construct_octet_string(
        OSSL_RAND_PARAM_TEST_ENTROPY, entropy, sizeof(entropy));
    parent_params[2] = OSSL_PARAM_construct_octet_string(
        OSSL_RAND_PARAM_TEST_NONCE, nonce, sizeof(nonce));
    parent_params[3] = OSSL_PARAM_construct_end();
    if (EVP_RAND_CTX_set_params(parent, parent_params) != 1 ||
        EVP_RAND_instantiate(parent, strength, 0, NULL, 0, NULL) != 1)
        goto done;

    drbg_rand = EVP_RAND_fetch(openssl_context, "HASH-DRBG", NULL);
    if (drbg_rand == NULL)
        goto done;
    private_drbg = EVP_RAND_CTX_new(drbg_rand, parent);
    if (private_drbg == NULL)
        goto done;
    drbg_params[0] =
        OSSL_PARAM_construct_utf8_string("digest", digest, sizeof(digest));
    drbg_params[1] = OSSL_PARAM_construct_end();
    if (EVP_RAND_CTX_set_params(private_drbg, drbg_params) != 1)
        goto done;
    instantiate_params[0] = OSSL_PARAM_construct_uint(
        OSSL_DRBG_PARAM_RESEED_REQUESTS, &reseed_requests);
    instantiate_params[1] = OSSL_PARAM_construct_end();
    if (EVP_RAND_instantiate(private_drbg, strength, 0, NULL, 0,
                             instantiate_params) != 1)
        goto done;

    /* Force the first child-DRBG reseed to fail due to insufficient test
     * entropy. Keygen then exercises the adapter's actual private-RNG path. */
    parent_params[0] = OSSL_PARAM_construct_octet_string(
        OSSL_RAND_PARAM_TEST_ENTROPY, &insufficient_entropy,
        sizeof(insufficient_entropy));
    parent_params[1] = OSSL_PARAM_construct_end();
    if (EVP_RAND_CTX_set_params(parent, parent_params) != 1 ||
        RAND_set0_private(openssl_context, private_drbg) != 1)
        goto done;
    private_drbg = NULL; /* RAND_set0_private owns the installed reference. */
    if (RAND_priv_bytes_ex(openssl_context, probe, sizeof(probe), strength) ==
        1)
        goto done;
    result = PQ_OK;

done:
    OPENSSL_cleanse(probe, sizeof(probe));
    EVP_RAND_CTX_free(private_drbg);
    EVP_RAND_CTX_free(parent);
    EVP_RAND_free(drbg_rand);
    EVP_RAND_free(test_rand);
    ERR_clear_error();
    return result;
}
#endif
