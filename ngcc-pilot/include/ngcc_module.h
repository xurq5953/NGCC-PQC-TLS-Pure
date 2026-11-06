#ifndef NGCC_MODULE_H
#define NGCC_MODULE_H

#include "ngcc_adapter.h"
#include <dlfcn.h>
#include <string.h>

/* Generated from a reviewed registry row. TLS names and wire code points are
 * deliberately separate from the identity and size of an algorithm module. */
typedef struct {
    const char *path;
    const char *getter;
    const char *algorithm_id;
    const char *parameter_id;
    const char *implementation_id;
    uint32_t kind;
    size_t public_key_bytes;
    size_t secret_key_bytes;
    size_t signature_bytes_max;
    size_t ciphertext_bytes;
    size_t shared_secret_bytes;
} ngcc_module_spec;

typedef struct {
    void *handle;
    const ngcc_algorithm_v1 *algorithm;
} ngcc_module;

static inline int ngcc_module_matches(const ngcc_module_spec *spec, const ngcc_algorithm_v1 *a) {
    if (!a || a->abi_version != NGCC_ABI_VERSION || a->kind != spec->kind ||
        !a->algorithm_id || strcmp(a->algorithm_id, spec->algorithm_id) ||
        !a->parameter_id || strcmp(a->parameter_id, spec->parameter_id) ||
        !a->implementation_id || strcmp(a->implementation_id, spec->implementation_id) ||
        !a->keypair || a->public_key_bytes != spec->public_key_bytes || a->secret_key_bytes != spec->secret_key_bytes ||
        a->signature_bytes_max != spec->signature_bytes_max || a->ciphertext_bytes != spec->ciphertext_bytes ||
        a->shared_secret_bytes != spec->shared_secret_bytes) return 0;
    if (a->kind == NGCC_KIND_SIGNATURE) return a->sign && a->verify;
    return a->kind == NGCC_KIND_KEM && a->encaps && a->decaps;
}

/* The caller supplies a zero-initialized module and retains it for as long
 * as any consumer can call its descriptor. No TLS library is linked here. */
static inline int ngcc_module_open(const ngcc_module_spec *spec, ngcc_module *module) {
    if (!spec || !module || module->handle || !spec->path || !spec->getter ||
        !spec->algorithm_id || !spec->parameter_id || !spec->implementation_id) return NGCC_ERR_INVALID;
    void *handle = dlopen(spec->path, RTLD_NOW | RTLD_LOCAL);
    if (!handle) return NGCC_ERR_UNSUPPORTED;
    ngcc_get_v1_fn getter = (ngcc_get_v1_fn)dlsym(handle, spec->getter);
    const ngcc_algorithm_v1 *algorithm = getter ? getter() : NULL;
    if (!ngcc_module_matches(spec, algorithm)) {
        dlclose(handle);
        return NGCC_ERR_INVALID;
    }
    module->handle = handle;
    module->algorithm = algorithm;
    return NGCC_OK;
}

static inline void ngcc_module_close(ngcc_module *module) {
    if (module && module->handle) {
        dlclose(module->handle);
        module->handle = NULL;
        module->algorithm = NULL;
    }
}

#endif
