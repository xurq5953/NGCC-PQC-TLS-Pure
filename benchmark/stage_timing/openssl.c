/* Measure the OpenSSL-compatible benchmark transports at their public EVP boundary. */
#include <openssl/evp.h>
#include <openssl/ssl.h>
#include <string.h>
#include <pthread.h>
#define NGCC_CPU_TRACE
#define NGCC_CALL_SUCCESS 1
#include "timing.h"

static int handshake(SSL *ssl, int (*call)(SSL *)) {
    if (active || SSL_is_init_finished(ssl)) return call(ssl);
    Stage stage = {.server = SSL_is_server(ssl), .cpu_unsupported = (SSL_get_mode(ssl) & SSL_MODE_ASYNC) != 0};
    active = &stage;
    int result = call(ssl);
    int saved_errno = errno;
    active = NULL;
    unsigned char random[32];
    if (SSL_get_client_random(ssl, random, sizeof(random)) == sizeof(random) && memcmp(random, (unsigned char[32]){0}, 32) != 0) {
        emit_stage(&stage, random, result == 1);
        emit_cpu(&stage, random, result == 1);
    }
    errno = saved_errno;
    return result;
}

int NGCC_WRAP(pthread_create)(pthread_t *thread, const pthread_attr_t *attr, void *(*entry)(void *), void *arg) {
    __typeof__(&pthread_create) call = original("pthread_create");
    if (active) active->cpu_unsupported = true;
    return call(thread, attr, entry, arg);
}

/* RFC 8446 section 4.4.3: chain signatures cannot match this exact domain. */
static bool server_certverify(const unsigned char *msg, size_t size) {
    static const char context[] = "TLS 1.3, server CertificateVerify";
    if (!msg || size < 64 + sizeof(context) + 32) return false;
    for (size_t i = 0; i < 64; ++i) if (msg[i] != 0x20) return false;
    return memcmp(msg + 64, context, sizeof(context)) == 0;
}

int NGCC_WRAP(SSL_connect)(SSL *ssl) {
    return handshake(ssl, original("SSL_connect"));
}

int NGCC_WRAP(SSL_accept)(SSL *ssl) {
    return handshake(ssl, original("SSL_accept"));
}

int NGCC_WRAP(SSL_do_handshake)(SSL *ssl) {
    return handshake(ssl, original("SSL_do_handshake"));
}

int NGCC_WRAP(EVP_PKEY_keygen)(EVP_PKEY_CTX *ctx, EVP_PKEY **key) {
    TIMED_TLS_CALL(EVP_PKEY_keygen, KEYGEN, key, !active->server, (ctx, key));
}

int NGCC_WRAP(EVP_DigestSign)(EVP_MD_CTX *ctx, unsigned char *sig, size_t *len, const unsigned char *msg, size_t size) {
    TIMED_TLS_CALL(EVP_DigestSign, SIGN, sig, active->server && server_certverify(msg, size), (ctx, sig, len, msg, size));
}

int NGCC_WRAP(EVP_DigestVerify)(EVP_MD_CTX *ctx, const unsigned char *sig, size_t len, const unsigned char *msg, size_t size) {
    TIMED_TLS_CALL(EVP_DigestVerify, VERIFY, sig, !active->server && server_certverify(msg, size), (ctx, sig, len, msg, size));
}

int NGCC_WRAP(EVP_PKEY_encapsulate)(EVP_PKEY_CTX *ctx, unsigned char *ct, size_t *ctlen, unsigned char *ss, size_t *sslen) {
    TIMED_TLS_CALL(EVP_PKEY_encapsulate, ENCAPS, ct && ss, active->server, (ctx, ct, ctlen, ss, sslen));
}

int NGCC_WRAP(EVP_PKEY_decapsulate)(EVP_PKEY_CTX *ctx, unsigned char *ss, size_t *sslen, const unsigned char *ct, size_t ctlen) {
    TIMED_TLS_CALL(EVP_PKEY_decapsulate, DECAPS, ss, !active->server, (ctx, ss, sslen, ct, ctlen));
}

int NGCC_WRAP(EVP_PKEY_derive)(EVP_PKEY_CTX *ctx, unsigned char *key, size_t *len) {
    TIMED_CALL(EVP_PKEY_derive, DERIVE, key, (ctx, key, len));
}

NGCC_INTERPOSE(pthread_create)
NGCC_INTERPOSE(SSL_connect)
NGCC_INTERPOSE(SSL_accept)
NGCC_INTERPOSE(SSL_do_handshake)
NGCC_INTERPOSE(EVP_PKEY_keygen)
NGCC_INTERPOSE(EVP_DigestSign)
NGCC_INTERPOSE(EVP_DigestVerify)
NGCC_INTERPOSE(EVP_PKEY_encapsulate)
NGCC_INTERPOSE(EVP_PKEY_decapsulate)
NGCC_INTERPOSE(EVP_PKEY_derive)
