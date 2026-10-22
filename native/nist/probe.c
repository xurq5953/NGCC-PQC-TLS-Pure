#include "ngcc_adapter.h"
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <openssl/evp.h>
#include <openssl/err.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s:%d %s\n", __FILE__, __LINE__, #x); ERR_print_errors_fp(stderr); exit(1); } } while (0)

int main(int argc, char **argv) {
    CHECK(argc == 4);
    void *module = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!module) { fprintf(stderr, "%s\n", dlerror()); return 1; }
    ngcc_get_v1_fn get = (ngcc_get_v1_fn)dlsym(module, argv[2]);
    CHECK(get);
    const ngcc_algorithm_v1 *a = get();
    CHECK(a && a->abi_version == NGCC_ABI_VERSION);
    uint8_t *pk = calloc(1, a->public_key_bytes);
    uint8_t *sk = calloc(1, a->secret_key_bytes);
    CHECK(pk && sk);
    CHECK(a->keypair(pk, a->public_key_bytes - 1, sk, a->secret_key_bytes) != 0);
    CHECK(a->keypair(pk, a->public_key_bytes, sk, a->secret_key_bytes) == 0);
    int interoperability = strcmp(argv[3], "-") != 0;
    EVP_PKEY *evp = NULL;
    if (interoperability) {
        evp = EVP_PKEY_new_raw_public_key_ex(NULL, argv[3], "provider=default", pk, a->public_key_bytes);
        CHECK(evp);
    }
    if (a->kind == NGCC_KIND_SIGNATURE) {
        const uint8_t message[] = "TLS CertificateVerify reference interoperability";
        uint8_t *sig = malloc(a->signature_bytes_max);
        size_t len = 0;
        CHECK(sig && a->sign && a->verify);
        CHECK(a->sign(sig, a->signature_bytes_max, &len, message, sizeof(message), sk, a->secret_key_bytes) == 0);
        CHECK(len && len <= a->signature_bytes_max);
        CHECK(a->verify(sig, len, message, sizeof(message), pk, a->public_key_bytes) == 0);
        if (interoperability) {
            EVP_MD_CTX *ctx = EVP_MD_CTX_new();
            CHECK(ctx && EVP_DigestVerifyInit_ex(ctx, NULL, NULL, NULL, "provider=default", evp, NULL) == 1);
            CHECK(EVP_DigestVerify(ctx, sig, len, message, sizeof(message)) == 1);
            EVP_MD_CTX_free(ctx);
        }
        sig[len / 2] ^= 1;
        CHECK(a->verify(sig, len, message, sizeof(message), pk, a->public_key_bytes) != 0);
        free(sig);
    } else {
        uint8_t *ct = calloc(1, a->ciphertext_bytes);
        uint8_t *ss1 = calloc(1, a->shared_secret_bytes);
        uint8_t *ss2 = calloc(1, a->shared_secret_bytes);
        CHECK(ct && ss1 && ss2 && a->encaps && a->decaps);
        CHECK(a->encaps(ct, a->ciphertext_bytes, ss1, a->shared_secret_bytes, pk, a->public_key_bytes) == 0);
        CHECK(a->decaps(ss2, a->shared_secret_bytes, ct, a->ciphertext_bytes, sk, a->secret_key_bytes) == 0);
        CHECK(memcmp(ss1, ss2, a->shared_secret_bytes) == 0);
        ct[0] ^= 1;
        int rc = a->decaps(ss2, a->shared_secret_bytes, ct, a->ciphertext_bytes, sk, a->secret_key_bytes);
        CHECK(rc != 0 || memcmp(ss1, ss2, a->shared_secret_bytes) != 0);
        if (interoperability) {
            EVP_PKEY_CTX *ctx = EVP_PKEY_CTX_new_from_pkey(NULL, evp, "provider=default");
            size_t ct_len = a->ciphertext_bytes, ss_len = a->shared_secret_bytes;
            CHECK(ctx && EVP_PKEY_encapsulate_init(ctx, NULL) == 1);
            CHECK(EVP_PKEY_encapsulate(ctx, ct, &ct_len, ss1, &ss_len) == 1);
            CHECK(a->decaps(ss2, a->shared_secret_bytes, ct, ct_len, sk, a->secret_key_bytes) == 0);
            CHECK(memcmp(ss1, ss2, ss_len) == 0);
            EVP_PKEY_CTX_free(ctx);
        }
        free(ct); free(ss1); free(ss2);
    }
    printf("{\"sizes\":{\"public_key_bytes\":%zu,\"secret_key_bytes\":%zu,\"signature_bytes_max\":%zu,\"ciphertext_bytes\":%zu,\"shared_secret_bytes\":%zu},\"openssl_interop\":\"%s\",\"primitive_checks\":[\"keypair\",\"roundtrip\",\"tamper rejection\",\"capacity rejection\"]}\n", a->public_key_bytes, a->secret_key_bytes, a->signature_bytes_max, a->ciphertext_bytes, a->shared_secret_bytes, interoperability ? "pass" : "not available in OpenSSL default provider");
    EVP_PKEY_free(evp);
    free(pk); free(sk);
    dlclose(module);
    return 0;
}
