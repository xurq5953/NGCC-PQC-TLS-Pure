/* Decode the registered OQS Reference signature SPKI and PKCS#8 layouts
 * through the openHiTLS provider interface. Native algorithms use their own
 * decoders. The bytes handed to the NGCC module are the original key bytes. */
#include "provider.h"
#include "bsl_asn1.h"
#include "bsl_params.h"
#include "crypt_codecskey.h"
#include "crypt_eal_pkey.h"
#include "crypt_eal_implprovider.h"
#include "crypt_errno.h"
#include "crypt_params_key.h"
#include <stdlib.h>

typedef struct {
    CRYPT_EAL_LibCtx *lib;
} Decoder;

static void *decoder_new(void *provider) {
    (void)provider;
    return calloc(1, sizeof(Decoder));
}

static int32_t decoder_set(void *ctx, const BSL_Param *params) {
    const BSL_Param *p = BSL_PARAM_FindConstParam(params, CRYPT_PARAM_DECODE_LIB_CTX);
    if (p != NULL) ((Decoder *)ctx)->lib = p->value;
    return CRYPT_SUCCESS;
}

static int32_t decoder_get(void *ctx, BSL_Param *params) {
    (void)ctx;
    BSL_Param *p = BSL_PARAM_FindParam(params, CRYPT_PARAM_DECODE_OUTPUT_FORMAT);
    if (p != NULL) p->value = (void *)"OBJECT";
    p = BSL_PARAM_FindParam(params, CRYPT_PARAM_DECODE_OUTPUT_TYPE);
    if (p != NULL) p->value = (void *)"HIGH_KEY";
    return CRYPT_SUCCESS;
}

static void decoder_free_output(void *ctx, BSL_Param *out) {
    (void)ctx;
    if (out == NULL) return;
    CRYPT_EAL_PkeyFreeCtx(out[0].value);
    free(out);
}

static int32_t import_key(Decoder *ctx, int32_t id, uint8_t *pub, uint32_t pub_len, uint8_t *priv, uint32_t priv_len, BSL_Param **out) {
    const hitls_ngcc_algorithm *algorithm = hitls_ngcc_by_id(id);
    if (algorithm == NULL || algorithm->spec->kind != NGCC_KIND_SIGNATURE ||
        pub_len != algorithm->spec->public_key_bytes || (priv != NULL && priv_len != algorithm->spec->secret_key_bytes)) {
        return CRYPT_DECODE_ERR_KEY_TYPE_NOT_MATCH;
    }
    CRYPT_EAL_PkeyCtx *key = CRYPT_EAL_ProviderPkeyNewCtx(ctx->lib, id, CRYPT_EAL_PKEY_SIGN_OPERATE, NULL);
    if (key == NULL) return CRYPT_INVALID_ARG;
    BSL_Param public_params[] = {{CRYPT_PARAM_PKEY_ENCODE_PUBKEY, BSL_PARAM_TYPE_OCTETS, pub, pub_len, 0}, BSL_PARAM_END};
    BSL_Param private_params[] = {{NGCC_PARAM_PRIVATE_KEY, BSL_PARAM_TYPE_OCTETS, priv, priv_len, 0}, BSL_PARAM_END};
    int32_t ret = CRYPT_EAL_PkeySetPubEx(key, public_params);
    if (ret == CRYPT_SUCCESS && priv != NULL) ret = CRYPT_EAL_PkeySetPrvEx(key, private_params);
    if (ret == CRYPT_SUCCESS) {
        *out = calloc(2, sizeof(BSL_Param));
        if (*out != NULL) {
            (*out)[0] = (BSL_Param){CRYPT_PARAM_DECODE_OBJECT_DATA, BSL_PARAM_TYPE_CTX_PTR, key, 0, 0};
            return CRYPT_SUCCESS;
        }
        ret = CRYPT_MEM_ALLOC_FAIL;
    }
    CRYPT_EAL_PkeyFreeCtx(key);
    return ret;
}

static int32_t decode_spki(Decoder *ctx, const BSL_Param *params, BSL_Param **out, bool sequence) {
    const BSL_Param *p = BSL_PARAM_FindConstParam(params, CRYPT_PARAM_DECODE_BUFFER_DATA);
    CRYPT_DECODE_SubPubkeyInfo info = {0};
    if (p == NULL || p->valueType != BSL_PARAM_TYPE_OCTETS) return CRYPT_INVALID_ARG;
    int32_t ret = CRYPT_DECODE_SubPubkey(p->value, p->valueLen, NULL, &info, sequence);
    if (ret != CRYPT_SUCCESS || info.pubKey.unusedBits != 0) return CRYPT_DECODE_ERR_KEY_TYPE_NOT_MATCH;
    return import_key(ctx, info.keyType, info.pubKey.buff, info.pubKey.len, NULL, 0, out);
}

static int32_t decode_public(void *ctx, const BSL_Param *in, BSL_Param **out) {
    return decode_spki(ctx, in, out, true);
}

static int32_t decode_public_body(void *ctx, const BSL_Param *in, BSL_Param **out) {
    return decode_spki(ctx, in, out, false);
}

static int32_t decode_private(void *ctx, const BSL_Param *params, BSL_Param **out) {
    const BSL_Param *p = BSL_PARAM_FindConstParam(params, CRYPT_PARAM_DECODE_BUFFER_DATA);
    CRYPT_ENCODE_DECODE_Pk8PrikeyInfo info = {0};
    if (p == NULL || p->valueType != BSL_PARAM_TYPE_OCTETS) return CRYPT_INVALID_ARG;
    if (CRYPT_DECODE_Pkcs8Info(p->value, p->valueLen, NULL, &info) != CRYPT_SUCCESS) return CRYPT_DECODE_ERR_KEY_TYPE_NOT_MATCH;
    const hitls_ngcc_algorithm *algorithm = hitls_ngcc_by_id(info.keyType);
    if (algorithm == NULL || algorithm->spec->kind != NGCC_KIND_SIGNATURE) return CRYPT_DECODE_ERR_KEY_TYPE_NOT_MATCH;
    uint8_t *raw = info.pkeyRawKey;
    uint32_t remaining = info.pkeyRawKeyLen, count = 0;
    if (BSL_ASN1_DecodeTagLen(BSL_ASN1_TAG_OCTETSTRING, &raw, &remaining, &count) != 0 || remaining != count ||
        count != algorithm->spec->secret_key_bytes + algorithm->spec->public_key_bytes) return CRYPT_INVALID_ARG;
    return import_key(ctx, info.keyType, raw + algorithm->spec->secret_key_bytes, algorithm->spec->public_key_bytes, raw, algorithm->spec->secret_key_bytes, out);
}

#define DECODER(name, decode) static const CRYPT_EAL_Func name[] = { \
    {CRYPT_DECODER_IMPL_NEWCTX, decoder_new}, {CRYPT_DECODER_IMPL_GETPARAM, decoder_get}, \
    {CRYPT_DECODER_IMPL_SETPARAM, decoder_set}, {CRYPT_DECODER_IMPL_DECODE, decode}, \
    {CRYPT_DECODER_IMPL_FREEOUTDATA, decoder_free_output}, {CRYPT_DECODER_IMPL_FREECTX, free}, CRYPT_EAL_FUNC_END }
DECODER(public_decoder, decode_public);
DECODER(public_body_decoder, decode_public_body);
DECODER(private_decoder, decode_private);

CRYPT_EAL_AlgInfo *hitls_ngcc_decoders(void) {
    static CRYPT_EAL_AlgInfo decoders[] = {
        {BSL_CID_DECODE_UNKNOWN, public_decoder, "provider=ngcc, inFormat=ASN1, inType=PUBKEY_SUBKEY, outFormat=OBJECT, outType=HIGH_KEY"},
        {BSL_CID_DECODE_UNKNOWN, public_body_decoder, "provider=ngcc, inFormat=ASN1, inType=PUBKEY_SUBKEY_WITHOUT_SEQ, outFormat=OBJECT, outType=HIGH_KEY"},
        {BSL_CID_DECODE_UNKNOWN, private_decoder, "provider=ngcc, inFormat=ASN1, inType=PRIKEY_PKCS8_UNENCRYPT, outFormat=OBJECT, outType=HIGH_KEY"},
        CRYPT_EAL_ALGINFO_END
    };
    return decoders;
}
