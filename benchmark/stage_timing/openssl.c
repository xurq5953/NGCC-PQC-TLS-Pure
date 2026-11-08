/* Measure the OpenSSL-compatible benchmark transports at their public EVP boundary. */
#include <openssl/evp.h>
#include <openssl/ssl.h>
#include <string.h>
#include "timing.h"

static int handshake(SSL *ssl, int (*call)(SSL *)) {
    if (active) return call(ssl);
    Stage stage = {0};
    active = &stage;
    int result = call(ssl);
    int saved_errno = errno;
    active = NULL;
    unsigned char random[32];
    if (SSL_get_client_random(ssl, random, sizeof(random)) == sizeof(random) && memcmp(random, (unsigned char[32]){0}, 32) != 0)
        emit_stage(&stage, random, result == 1);
    errno = saved_errno;
    return result;
}

int SSL_connect(SSL *ssl) {
    return handshake(ssl, original("SSL_connect"));
}

int SSL_accept(SSL *ssl) {
    return handshake(ssl, original("SSL_accept"));
}

int SSL_do_handshake(SSL *ssl) {
    return handshake(ssl, original("SSL_do_handshake"));
}

int EVP_PKEY_keygen(EVP_PKEY_CTX *ctx, EVP_PKEY **key) {
    TIMED_CALL(EVP_PKEY_keygen, KEYGEN, key, (ctx, key));
}

int EVP_DigestSign(EVP_MD_CTX *ctx, unsigned char *sig, size_t *len, const unsigned char *msg, size_t size) {
    TIMED_CALL(EVP_DigestSign, SIGN, sig, (ctx, sig, len, msg, size));
}

int EVP_DigestVerify(EVP_MD_CTX *ctx, const unsigned char *sig, size_t len, const unsigned char *msg, size_t size) {
    TIMED_CALL(EVP_DigestVerify, VERIFY, sig, (ctx, sig, len, msg, size));
}

int EVP_PKEY_encapsulate(EVP_PKEY_CTX *ctx, unsigned char *ct, size_t *ctlen, unsigned char *ss, size_t *sslen) {
    TIMED_CALL(EVP_PKEY_encapsulate, ENCAPS, ct && ss, (ctx, ct, ctlen, ss, sslen));
}

int EVP_PKEY_decapsulate(EVP_PKEY_CTX *ctx, unsigned char *ss, size_t *sslen, const unsigned char *ct, size_t ctlen) {
    TIMED_CALL(EVP_PKEY_decapsulate, DECAPS, ss, (ctx, ss, sslen, ct, ctlen));
}

int EVP_PKEY_derive(EVP_PKEY_CTX *ctx, unsigned char *key, size_t *len) {
    TIMED_CALL(EVP_PKEY_derive, DERIVE, key, (ctx, key, len));
}
