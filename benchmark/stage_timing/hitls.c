/* Measure the openHiTLS transport at its public-key operation boundary. */
#include "hitls.h"
#include "crypt_eal_pkey.h"
#include "timing.h"

static int handshake(HITLS_Ctx *ctx, int (*call)(HITLS_Ctx *)) {
    Stage stage = {0};
    active = &stage;
    int result = call(ctx);
    active = NULL;
    unsigned char random[32];
    uint32_t len = sizeof(random);
    if (result == 0 && HITLS_GetHsRandom(ctx, random, &len, true) == 0 && len == sizeof(random))
        emit_stage(&stage, random, true);
    return result;
}

int HITLS_Connect(HITLS_Ctx *ctx) {
    return handshake(ctx, original("HITLS_Connect"));
}

int HITLS_Accept(HITLS_Ctx *ctx) {
    return handshake(ctx, original("HITLS_Accept"));
}

int CRYPT_EAL_PkeyGen(CRYPT_EAL_PkeyCtx *ctx) {
    TIMED_CALL(CRYPT_EAL_PkeyGen, KEYGEN, true, (ctx));
}

int CRYPT_EAL_PkeySign(const CRYPT_EAL_PkeyCtx *ctx, CRYPT_MD_AlgId md, const uint8_t *msg, uint32_t size, uint8_t *sig, uint32_t *len) {
    TIMED_CALL(CRYPT_EAL_PkeySign, SIGN, sig, (ctx, md, msg, size, sig, len));
}

int CRYPT_EAL_PkeyVerify(const CRYPT_EAL_PkeyCtx *ctx, CRYPT_MD_AlgId md, const uint8_t *msg, uint32_t size, const uint8_t *sig, uint32_t len) {
    TIMED_CALL(CRYPT_EAL_PkeyVerify, VERIFY, sig, (ctx, md, msg, size, sig, len));
}

int CRYPT_EAL_PkeyEncaps(const CRYPT_EAL_PkeyCtx *ctx, uint8_t *ct, uint32_t *ctlen, uint8_t *ss, uint32_t *sslen) {
    TIMED_CALL(CRYPT_EAL_PkeyEncaps, ENCAPS, ct && ss, (ctx, ct, ctlen, ss, sslen));
}

int CRYPT_EAL_PkeyDecaps(const CRYPT_EAL_PkeyCtx *ctx, const uint8_t *ct, uint32_t ctlen, uint8_t *ss, uint32_t *sslen) {
    TIMED_CALL(CRYPT_EAL_PkeyDecaps, DECAPS, ss, (ctx, ct, ctlen, ss, sslen));
}

int CRYPT_EAL_PkeyComputeShareKey(const CRYPT_EAL_PkeyCtx *ctx, const CRYPT_EAL_PkeyCtx *peer, uint8_t *ss, uint32_t *len) {
    TIMED_CALL(CRYPT_EAL_PkeyComputeShareKey, DERIVE, ss, (ctx, peer, ss, len));
}
