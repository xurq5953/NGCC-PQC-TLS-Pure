#include <oqs/oqs.h>
#include <openssl/provider.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(void) {
    static const uint8_t message[] = "P01 liboqs ML-DSA-65 smoke message";
    OSSL_PROVIDER *default_provider = NULL;
    OSSL_PROVIDER *oqs_provider = NULL;
    OQS_SIG *signature = NULL;
    uint8_t *public_key = NULL;
    uint8_t *secret_key = NULL;
    uint8_t *signature_bytes = NULL;
    size_t signature_len = 0;
    unsigned int assertions = 0;
    int exit_code = 1;

    default_provider = OSSL_PROVIDER_load(NULL, "default");
    if (default_provider == NULL) {
        fprintf(stderr, "default_provider_load=FAIL\n");
        goto cleanup;
    }
    assertions++;
    oqs_provider = OSSL_PROVIDER_load(NULL, "oqsprovider");
    if (oqs_provider == NULL) {
        fprintf(stderr, "oqsprovider_load=FAIL\n");
        goto cleanup;
    }
    assertions++;

    signature = OQS_SIG_new("ML-DSA-65");
    if (signature == NULL) {
        fprintf(stderr, "algorithm=ML-DSA-65 unavailable in liboqs\n");
        goto cleanup;
    }
    assertions++;

    public_key = malloc(signature->length_public_key);
    secret_key = malloc(signature->length_secret_key);
    signature_bytes = malloc(signature->length_signature);
    if (public_key == NULL || secret_key == NULL || signature_bytes == NULL) {
        fprintf(stderr, "allocation=FAIL\n");
        goto cleanup;
    }
    assertions++;

    if (OQS_SIG_keypair(signature, public_key, secret_key) != OQS_SUCCESS) {
        fprintf(stderr, "keygen=FAIL\n");
        goto cleanup;
    }
    assertions++;
    if (OQS_SIG_sign(signature, signature_bytes, &signature_len,
                     message, sizeof(message) - 1, secret_key) != OQS_SUCCESS) {
        fprintf(stderr, "sign=FAIL\n");
        goto cleanup;
    }
    assertions++;
    if (signature_len == 0 || signature_len > signature->length_signature) {
        fprintf(stderr, "signature_length=FAIL\n");
        goto cleanup;
    }
    assertions++;
    if (OQS_SIG_verify(signature, message, sizeof(message) - 1,
                       signature_bytes, signature_len, public_key) != OQS_SUCCESS) {
        fprintf(stderr, "verify=FAIL\n");
        goto cleanup;
    }
    assertions++;

    {
        uint8_t changed_message[sizeof(message) - 1];
        memcpy(changed_message, message, sizeof(changed_message));
        changed_message[0] ^= 1U;
        if (OQS_SIG_verify(signature, changed_message, sizeof(changed_message),
                           signature_bytes, signature_len, public_key) == OQS_SUCCESS) {
            fprintf(stderr, "negative_verify=FAIL\n");
            goto cleanup;
        }
        assertions++;
    }

    printf("{\"liboqs_version\":\"%s\",\"algorithm\":\"ML-DSA-65\",\"provider_load\":\"PASS\","
           "\"keygen\":\"PASS\",\"sign\":\"PASS\",\"verify\":\"PASS\","
           "\"negative_verify\":\"PASS\",\"signature_length\":%zu,"
           "\"signature_capacity\":%zu,\"assertions\":%u,"
           "\"rng\":\"liboqs-default-openssl-rand-bytes\"}\n",
           OQS_version(), signature_len, signature->length_signature, assertions);
    exit_code = 0;

cleanup:
    if (signature_bytes != NULL) {
        OQS_MEM_cleanse(signature_bytes, signature->length_signature);
        free(signature_bytes);
    }
    if (secret_key != NULL) {
        OQS_MEM_cleanse(secret_key, signature->length_secret_key);
        free(secret_key);
    }
    free(public_key);
    if (signature != NULL) {
        OQS_SIG_free(signature);
    }
    if (oqs_provider != NULL) {
        OSSL_PROVIDER_unload(oqs_provider);
    }
    if (default_provider != NULL) {
        OSSL_PROVIDER_unload(default_provider);
    }
    return exit_code;
}
