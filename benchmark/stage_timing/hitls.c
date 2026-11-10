/* Measure the openHiTLS transport at its public-key operation boundary. */
#include "hitls.h"
#include "crypt_eal_pkey.h"
#include <string.h>
#define NGCC_CPU_TRACE
#define NGCC_CALL_SUCCESS 0
#include "timing.h"

static int handshake(HITLS_Ctx *ctx, int (*call)(HITLS_Ctx *), bool server) {
    if (active) return call(ctx);
    Stage stage = {.server = server};
    active = &stage;
    int result = call(ctx);
    active = NULL;
    unsigned char random[32];
    uint32_t len = sizeof(random);
    if (HITLS_GetHsRandom(ctx, random, &len, true) == 0 && len == sizeof(random)) {
        emit_stage(&stage, random, result == 0);
        emit_cpu(&stage, random, result == 0);
    }
    return result;
}

static bool server_certverify(const uint8_t *msg, uint32_t size) {
    static const char context[] = "TLS 1.3, server CertificateVerify";
    if (!msg || size < 64 + sizeof(context) + 32) return false;
    for (size_t i = 0; i < 64; ++i) if (msg[i] != 0x20) return false;
    return memcmp(msg + 64, context, sizeof(context)) == 0;
}

int NGCC_WRAP(HITLS_Connect)(HITLS_Ctx *ctx) {
    return handshake(ctx, original("HITLS_Connect"), false);
}

int NGCC_WRAP(HITLS_Accept)(HITLS_Ctx *ctx) {
    return handshake(ctx, original("HITLS_Accept"), true);
}

int NGCC_WRAP(CRYPT_EAL_PkeyGen)(CRYPT_EAL_PkeyCtx *ctx) {
    TIMED_TLS_CALL(CRYPT_EAL_PkeyGen, KEYGEN, true, !active->server, (ctx));
}

int NGCC_WRAP(CRYPT_EAL_PkeySign)(const CRYPT_EAL_PkeyCtx *ctx, CRYPT_MD_AlgId md, const uint8_t *msg, uint32_t size, uint8_t *sig, uint32_t *len) {
    TIMED_TLS_CALL(CRYPT_EAL_PkeySign, SIGN, sig, active->server && server_certverify(msg, size), (ctx, md, msg, size, sig, len));
}

int NGCC_WRAP(CRYPT_EAL_PkeyVerify)(const CRYPT_EAL_PkeyCtx *ctx, CRYPT_MD_AlgId md, const uint8_t *msg, uint32_t size, const uint8_t *sig, uint32_t len) {
    TIMED_TLS_CALL(CRYPT_EAL_PkeyVerify, VERIFY, sig, !active->server && server_certverify(msg, size), (ctx, md, msg, size, sig, len));
}

int NGCC_WRAP(CRYPT_EAL_PkeyEncaps)(const CRYPT_EAL_PkeyCtx *ctx, uint8_t *ct, uint32_t *ctlen, uint8_t *ss, uint32_t *sslen) {
    TIMED_TLS_CALL(CRYPT_EAL_PkeyEncaps, ENCAPS, ct && ss, active->server, (ctx, ct, ctlen, ss, sslen));
}

int NGCC_WRAP(CRYPT_EAL_PkeyDecaps)(const CRYPT_EAL_PkeyCtx *ctx, const uint8_t *ct, uint32_t ctlen, uint8_t *ss, uint32_t *sslen) {
    TIMED_TLS_CALL(CRYPT_EAL_PkeyDecaps, DECAPS, ss, !active->server, (ctx, ct, ctlen, ss, sslen));
}

int NGCC_WRAP(CRYPT_EAL_PkeyComputeShareKey)(const CRYPT_EAL_PkeyCtx *ctx, const CRYPT_EAL_PkeyCtx *peer, uint8_t *ss, uint32_t *len) {
    TIMED_CALL(CRYPT_EAL_PkeyComputeShareKey, DERIVE, ss, (ctx, peer, ss, len));
}

NGCC_INTERPOSE(HITLS_Connect)
NGCC_INTERPOSE(HITLS_Accept)
NGCC_INTERPOSE(CRYPT_EAL_PkeyGen)
NGCC_INTERPOSE(CRYPT_EAL_PkeySign)
NGCC_INTERPOSE(CRYPT_EAL_PkeyVerify)
NGCC_INTERPOSE(CRYPT_EAL_PkeyEncaps)
NGCC_INTERPOSE(CRYPT_EAL_PkeyDecaps)
NGCC_INTERPOSE(CRYPT_EAL_PkeyComputeShareKey)
