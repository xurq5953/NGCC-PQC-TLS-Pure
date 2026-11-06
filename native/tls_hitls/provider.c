/* openHiTLS provider functions translating key operations to the shared NGCC ABI. */
#include "provider.h"
#include "bsl_obj.h"
#include "bsl_sal.h"
#include "crypt_algid.h"
#include "crypt_errno.h"
#include "crypt_params_key.h"
#include "hitls_type.h"
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const hitls_ngcc_algorithm *row;
    ngcc_module module;
    pthread_mutex_t load_lock;
    uint8_t *pub, *prv;
} Key;

const hitls_ngcc_algorithm *hitls_ngcc_by_id(int32_t cid) {
    for (size_t i = 0; i < hitls_ngcc_count; ++i) {
        if (hitls_ngcc_algorithms[i].alg_id == cid && hitls_ngcc_algorithms[i].spec) return &hitls_ngcc_algorithms[i];
    }
    return NULL;
}

static void *new_key(void *provider, int32_t id) {
    (void)provider;
    const hitls_ngcc_algorithm *row = hitls_ngcc_by_id(id);
    if (!row) return NULL;
    Key *key = calloc(1, sizeof(*key));
    if (key && pthread_mutex_init(&key->load_lock, NULL) != 0) {
        free(key);
        return NULL;
    }
    if (key) key->row = row;
    return key;
}

static void free_key(void *ctx) {
    Key *key = ctx;
    if (!key) return;
    free(key->pub);
    if (key->prv) {
        BSL_SAL_CleanseData(key->prv, key->row->spec->secret_key_bytes);
        free(key->prv);
    }
    ngcc_module_close(&key->module);
    pthread_mutex_destroy(&key->load_lock);
    free(key);
}

static int copy_bytes(uint8_t **dst, const uint8_t *src, size_t n) {
    if (!*dst && (*dst = malloc(n)) == NULL) return CRYPT_MEM_ALLOC_FAIL;
    memcpy(*dst, src, n);
    return CRYPT_SUCCESS;
}

static void *dup_key(const void *ctx) {
    const Key *key = ctx;
    Key *copy = new_key(NULL, key->row->alg_id);
    if (!copy) return NULL;
    const ngcc_module_spec *spec = key->row->spec;
    if ((key->pub && copy_bytes(&copy->pub, key->pub, spec->public_key_bytes)) ||
        (key->prv && copy_bytes(&copy->prv, key->prv, spec->secret_key_bytes))) {
        free_key(copy);
        return NULL;
    }
    return copy;
}

static const ngcc_algorithm_v1 *operations(Key *key) {
    pthread_mutex_lock(&key->load_lock);
    if (!key->module.handle) ngcc_module_open(key->row->spec, &key->module);
    const ngcc_algorithm_v1 *algorithm = key->module.algorithm;
    pthread_mutex_unlock(&key->load_lock);
    return algorithm;
}

static int generate(void *ctx) {
    Key *key = ctx;
    const ngcc_algorithm_v1 *a = operations(key);
    if (!a) return CRYPT_NOT_SUPPORT;
    uint8_t *pub = malloc(a->public_key_bytes);
    uint8_t *prv = malloc(a->secret_key_bytes);
    int ret = CRYPT_MEM_ALLOC_FAIL;
    if (pub && prv) {
        ret = a->keypair(pub, a->public_key_bytes, prv, a->secret_key_bytes) == NGCC_OK ? CRYPT_SUCCESS : CRYPT_INVALID_ARG;
        if (ret == CRYPT_SUCCESS) {
            uint8_t *old_pub = key->pub, *old_prv = key->prv;
            key->pub = pub;
            key->prv = prv;
            pub = old_pub;
            prv = old_prv;
        }
    }
    if (prv) BSL_SAL_CleanseData(prv, a->secret_key_bytes);
    free(prv);
    free(pub);
    return ret;
}

static int set_key(Key *key, const BSL_Param *params, bool priv) {
    int32_t tag = priv ? NGCC_PARAM_PRIVATE_KEY : CRYPT_PARAM_PKEY_ENCODE_PUBKEY;
    const BSL_Param *p = BSL_PARAM_FindConstParam(params, tag);
    size_t n = priv ? key->row->spec->secret_key_bytes : key->row->spec->public_key_bytes;
    if (!p || p->valueType != BSL_PARAM_TYPE_OCTETS || !p->value || p->valueLen != n) return CRYPT_INVALID_ARG;
    return copy_bytes(priv ? &key->prv : &key->pub, p->value, n);
}

static int set_pub(void *key, const BSL_Param *p) { return set_key(key, p, false); }
static int set_prv(void *key, const BSL_Param *p) { return set_key(key, p, true); }

static int get_key(const Key *key, BSL_Param *params, bool priv) {
    int32_t tag = priv ? NGCC_PARAM_PRIVATE_KEY : CRYPT_PARAM_PKEY_ENCODE_PUBKEY;
    BSL_Param *p = BSL_PARAM_FindParam(params, tag);
    const uint8_t *src = priv ? key->prv : key->pub;
    size_t n = priv ? key->row->spec->secret_key_bytes : key->row->spec->public_key_bytes;
    if (!src || !p || p->valueType != BSL_PARAM_TYPE_OCTETS || !p->value || p->valueLen < n) return CRYPT_INVALID_ARG;
    memcpy(p->value, src, n);
    p->useLen = (uint32_t)n;
    return CRYPT_SUCCESS;
}

static int get_pub(const void *key, BSL_Param *p) { return get_key(key, p, false); }
static int get_prv(const void *key, BSL_Param *p) { return get_key(key, p, true); }

static int key_ctrl(void *ctx, int32_t op, void *value, uint32_t len) {
    Key *key = ctx;
    const ngcc_module_spec *s = key->row->spec;
    if (!value || len != sizeof(int32_t)) return CRYPT_INVALID_ARG;
    int32_t *out = value;
    switch (op) {
        case CRYPT_CTRL_GET_PARAID: *out = key->row->parameter; break;
        case CRYPT_CTRL_SET_PARA_BY_ID: return *out == key->row->parameter ? CRYPT_SUCCESS : CRYPT_INVALID_ARG;
        case CRYPT_CTRL_GET_BITS: *out = (int32_t)(s->public_key_bytes * 8); break;
        case CRYPT_CTRL_GET_SECBITS: *out = key->row->bits; break;
        case CRYPT_CTRL_GET_SIGNLEN: *out = (int32_t)s->signature_bytes_max; break;
        case CRYPT_CTRL_GET_PUBKEY_LEN: *out = (int32_t)s->public_key_bytes; break;
        case CRYPT_CTRL_GET_PRVKEY_LEN: *out = (int32_t)s->secret_key_bytes; break;
        case CRYPT_CTRL_GET_SHARED_KEY_LEN: *out = (int32_t)s->shared_secret_bytes; break;
        case CRYPT_CTRL_GET_CIPHERTEXT_LEN: *out = (int32_t)s->ciphertext_bytes; break;
        default: return CRYPT_NOT_SUPPORT;
    }
    return CRYPT_SUCCESS;
}

static int compare_keys(const void *first, const void *second) {
    const Key *a = first, *b = second;
    if (!a || !b || a->row != b->row || !a->pub || !b->pub) return CRYPT_INVALID_ARG;
    return memcmp(a->pub, b->pub, a->row->spec->public_key_bytes) == 0 ? CRYPT_SUCCESS : CRYPT_EAL_PKEY_CHECK_ERROR;
}

static int sign(void *ctx, int32_t md, const uint8_t *data, uint32_t n, uint8_t *out, uint32_t *len) {
    (void)md;
    Key *key = ctx;
    const ngcc_algorithm_v1 *a = operations(key);
    if (!a || !key->prv || !out || !len || *len < a->signature_bytes_max) return CRYPT_INVALID_ARG;
    size_t used = 0;
    if (a->sign(out, *len, &used, data, n, key->prv, a->secret_key_bytes) != NGCC_OK || used > *len) return CRYPT_INVALID_ARG;
    *len = (uint32_t)used;
    return CRYPT_SUCCESS;
}

static int verify(const void *ctx, int32_t md, const uint8_t *data, uint32_t n, uint8_t *sig, uint32_t len) {
    (void)md;
    Key *key = (Key *)ctx;
    const ngcc_algorithm_v1 *a = operations(key);
    if (!a || !key->pub || !sig) return CRYPT_INVALID_ARG;
    return a->verify(sig, len, data, n, key->pub, a->public_key_bytes) == NGCC_OK ? CRYPT_SUCCESS : CRYPT_EAL_PKEY_CHECK_ERROR;
}

static int check_key(uint32_t mode, const void *first, const void *second) {
    /* openHiTLS exchanges a certificate public key and a private key here.
     * The ABI signs a challenge because secret-key encodings vary by scheme. */
    static const uint8_t challenge[] = "openHiTLS NGCC key pair check";
    const Key *pub = first;
    Key *prv = (Key *)second;
    if (mode != 1 || !pub || !prv || pub->row != prv->row || pub->row->kind != NGCC_KIND_SIGNATURE) return CRYPT_NOT_SUPPORT;
    uint32_t len = (uint32_t)pub->row->spec->signature_bytes_max;
    uint8_t *sig = malloc(len);
    if (!sig) return CRYPT_MEM_ALLOC_FAIL;
    int ret = sign(prv, BSL_CID_UNKNOWN, challenge, sizeof(challenge) - 1, sig, &len);
    if (ret == CRYPT_SUCCESS) ret = verify(pub, BSL_CID_UNKNOWN, challenge, sizeof(challenge) - 1, sig, len);
    free(sig);
    return ret;
}

static int init_kem(const void *key, BSL_Param *params) {
    (void)params;
    return key ? CRYPT_SUCCESS : CRYPT_NULL_INPUT;
}

static int encaps(const void *ctx, uint8_t *cipher, uint32_t *clen, uint8_t *secret, uint32_t *slen) {
    Key *key = (Key *)ctx;
    const ngcc_algorithm_v1 *a = operations(key);
    if (!a || !key->pub || !cipher || !clen || !secret || !slen || *clen < a->ciphertext_bytes || *slen < a->shared_secret_bytes) return CRYPT_INVALID_ARG;
    if (a->encaps(cipher, *clen, secret, *slen, key->pub, a->public_key_bytes) != NGCC_OK) return CRYPT_INVALID_ARG;
    *clen = (uint32_t)a->ciphertext_bytes;
    *slen = (uint32_t)a->shared_secret_bytes;
    return CRYPT_SUCCESS;
}

static int decaps(const void *ctx, uint8_t *cipher, uint32_t clen, uint8_t *secret, uint32_t *slen) {
    Key *key = (Key *)ctx;
    const ngcc_algorithm_v1 *a = operations(key);
    if (!a || !key->prv || !cipher || !secret || !slen || clen != a->ciphertext_bytes || *slen < a->shared_secret_bytes) return CRYPT_INVALID_ARG;
    if (a->decaps(secret, *slen, cipher, clen, key->prv, a->secret_key_bytes) != NGCC_OK) return CRYPT_INVALID_ARG;
    *slen = (uint32_t)a->shared_secret_bytes;
    return CRYPT_SUCCESS;
}

const CRYPT_EAL_Func ngcc_key_methods[] = {
    {CRYPT_EAL_IMPLPKEYMGMT_NEWCTX, new_key}, {CRYPT_EAL_IMPLPKEYMGMT_GENKEY, generate},
    {CRYPT_EAL_IMPLPKEYMGMT_SETPUB, set_pub}, {CRYPT_EAL_IMPLPKEYMGMT_SETPRV, set_prv},
    {CRYPT_EAL_IMPLPKEYMGMT_GETPUB, get_pub}, {CRYPT_EAL_IMPLPKEYMGMT_GETPRV, get_prv},
    {CRYPT_EAL_IMPLPKEYMGMT_DUPCTX, dup_key}, {CRYPT_EAL_IMPLPKEYMGMT_CTRL, key_ctrl},
    {CRYPT_EAL_IMPLPKEYMGMT_COMPARE, compare_keys}, {CRYPT_EAL_IMPLPKEYMGMT_CHECK, check_key},
    {CRYPT_EAL_IMPLPKEYMGMT_FREECTX, free_key}, CRYPT_EAL_FUNC_END
};
const CRYPT_EAL_Func ngcc_sign_methods[] = {
    {CRYPT_EAL_IMPLPKEYSIGN_SIGN, sign}, {CRYPT_EAL_IMPLPKEYSIGN_VERIFY, verify}, CRYPT_EAL_FUNC_END
};
const CRYPT_EAL_Func ngcc_kem_methods[] = {
    {CRYPT_EAL_IMPLPKEYKEM_ENCAPSULATE_INIT, init_kem}, {CRYPT_EAL_IMPLPKEYKEM_DECAPSULATE_INIT, init_kem},
    {CRYPT_EAL_IMPLPKEYKEM_ENCAPSULATE, encaps}, {CRYPT_EAL_IMPLPKEYKEM_DECAPSULATE, decaps}, CRYPT_EAL_FUNC_END
};

extern CRYPT_EAL_AlgInfo ngcc_keys[], ngcc_signatures[], ngcc_kems[];

static int query(void *ctx, int32_t op, CRYPT_EAL_AlgInfo **out) {
    (void)ctx;
    switch (op) {
        case CRYPT_EAL_OPERAID_KEYMGMT: *out = ngcc_keys; break;
        case CRYPT_EAL_OPERAID_SIGN: *out = ngcc_signatures; break;
        case CRYPT_EAL_OPERAID_KEM: *out = ngcc_kems; break;
        case CRYPT_EAL_OPERAID_DECODER: *out = hitls_ngcc_decoders(); break;
        default: return CRYPT_NOT_SUPPORT;
    }
    return *out ? CRYPT_SUCCESS : CRYPT_NOT_SUPPORT;
}

#define CAP(key, type, field) {CRYPT_PARAM_CAP_TLS_##key, BSL_PARAM_TYPE_##type, (void *)&(field), sizeof(field), 0}
#define NAME(key, field) {CRYPT_PARAM_CAP_TLS_##key, BSL_PARAM_TYPE_OCTETS_PTR, (void *)(field), (uint32_t)strlen(field), 0}

static int get_caps(void *ctx, int32_t cmd, CRYPT_EAL_ProcessFuncCb callback, void *args) {
    (void)ctx;
    const uint32_t version = TLS13_VERSION_BIT;
    const int32_t no_hash = BSL_CID_UNKNOWN;
    const bool is_kem = true;
    for (size_t i = 0; i < hitls_ngcc_count; ++i) {
        const hitls_ngcc_algorithm *a = &hitls_ngcc_algorithms[i];
        if (!a->tls_enabled) continue;
        int ret = CRYPT_SUCCESS;
        if (cmd == CRYPT_EAL_GET_GROUP_CAP && a->kind == NGCC_KIND_KEM) {
            BSL_Param group[] = {
                NAME(GROUP_IANA_GROUP_NAME, a->name), CAP(GROUP_IANA_GROUP_ID, UINT16, a->wire),
                CAP(GROUP_PARA_ID, INT32, a->parameter), CAP(GROUP_ALG_ID, INT32, a->alg_id),
                CAP(GROUP_SEC_BITS, INT32, a->bits), CAP(GROUP_VERSION_BITS, UINT32, version), CAP(GROUP_IS_KEM, BOOL, is_kem),
                CAP(GROUP_PUBKEY_LEN, INT32, a->pub), CAP(GROUP_SHAREDKEY_LEN, INT32, a->secret),
                CAP(GROUP_CIPHERTEXT_LEN, INT32, a->ciphertext), {0}
            };
            ret = callback(group, args);
        } else if (cmd == CRYPT_EAL_GET_SIGALG_CAP && a->kind == NGCC_KIND_SIGNATURE) {
            BSL_Param sig[] = {
                NAME(SIGNALG_IANA_SIGN_NAME, a->name), CAP(SIGNALG_IANA_SIGN_ID, UINT16, a->wire),
                CAP(SIGNALG_KEY_TYPE, INT32, a->alg_id), CAP(SIGNALG_PARA_ID, INT32, a->parameter),
                CAP(SIGNALG_SIGNWITHMD_ID, INT32, a->sign_id), CAP(SIGNALG_SIGN_ID, INT32, a->alg_id),
                CAP(SIGNALG_MD_ID, INT32, no_hash), CAP(SIGNALG_SEC_BITS, INT32, a->bits),
                CAP(SIGNALG_CHAIN_VERSION_BITS, UINT32, version), CAP(SIGNALG_CERT_VERSION_BITS, UINT32, version), {0}
            };
            ret = callback(sig, args);
        }
        if (ret != CRYPT_SUCCESS) return ret;
    }
    return CRYPT_SUCCESS;
}

static CRYPT_EAL_Func provider_methods[] = {
    {CRYPT_EAL_PROVCB_QUERY, query}, {CRYPT_EAL_PROVCB_GETCAPS, get_caps}, CRYPT_EAL_FUNC_END
};

int32_t CRYPT_EAL_ProviderInit(CRYPT_EAL_ProvMgrCtx *mgr, BSL_Param *params, CRYPT_EAL_Func *caps, CRYPT_EAL_Func **out, void **ctx) {
    (void)params;
    (void)caps;
    for (size_t i = 0; i < hitls_ngcc_count; ++i) {
        const hitls_ngcc_algorithm *a = &hitls_ngcc_algorithms[i];
        if (!a->spec || a->kind != NGCC_KIND_SIGNATURE) continue;
        int ret = BSL_OBJ_Create((char *)a->oid_der, a->oid_len, a->name, a->alg_id);
        if (ret != CRYPT_SUCCESS) return ret;
        ret = BSL_OBJ_CreateSignId(a->sign_id, a->alg_id, BSL_CID_UNKNOWN);
        if (ret != CRYPT_SUCCESS) return ret;
    }
    *ctx = mgr;
    *out = provider_methods;
    return CRYPT_SUCCESS;
}
