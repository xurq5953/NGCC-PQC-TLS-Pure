#ifndef NGCC_HITLS_PROVIDER_H
#define NGCC_HITLS_PROVIDER_H

#include "crypt_eal_implprovider.h"
#include "ngcc_module.h"

#define NGCC_PARAM_PRIVATE_KEY 82001

typedef struct {
    const ngcc_module_spec *spec;
    const char *name;
    const char *oid_der;
    uint32_t oid_len;
    int32_t alg_id;
    int32_t parameter;
    int32_t sign_id;
    uint16_t wire;
    int32_t bits;
    uint32_t kind;
    int32_t pub, secret, ciphertext;
    bool tls_enabled;
} hitls_ngcc_algorithm;

extern const hitls_ngcc_algorithm hitls_ngcc_algorithms[];
extern const size_t hitls_ngcc_count;
const hitls_ngcc_algorithm *hitls_ngcc_by_id(int32_t cid);
CRYPT_EAL_AlgInfo *hitls_ngcc_decoders(void);

#endif
