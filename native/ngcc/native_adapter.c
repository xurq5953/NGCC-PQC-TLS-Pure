#include "pqfin.h"
#include "ngcc_adapter.h"
#include "config.h"

#include <dlfcn.h>
#include <stdlib.h>
#include <string.h>

/* One executable selects one immutable descriptor. No task-controlled paths. */
static const ngcc_algorithm_v1 *algorithm;
static void *module;

typedef struct {
    unsigned char *bytes;
    size_t length;
    int private_key;
} ngcc_key;

static int initialize(void) {
    if (algorithm) return PQ_OK;
    module = dlopen(NGCC_MODULE_PATH, RTLD_NOW | RTLD_LOCAL);
    if (!module) return PQ_UNAVAILABLE;
    ngcc_get_v1_fn getter = (ngcc_get_v1_fn)dlsym(module, NGCC_GETTER_NAME);
    const ngcc_algorithm_v1 *value = getter ? getter() : NULL;
    if (!value || value->abi_version != NGCC_ABI_VERSION || value->kind != NGCC_KIND_SIGNATURE ||
        !value->algorithm_id || !value->parameter_id || !value->implementation_id ||
        strcmp(value->algorithm_id, NGCC_DESCRIPTOR_ALGORITHM) ||
        strcmp(value->parameter_id, NGCC_DESCRIPTOR_PARAMETER) ||
        strcmp(value->implementation_id, NGCC_DESCRIPTOR_IMPLEMENTATION) ||
        value->public_key_bytes != NGCC_PUBLIC_BYTES || value->secret_key_bytes != NGCC_PRIVATE_BYTES ||
        value->signature_bytes_max != NGCC_SIGNATURE_BYTES || value->ciphertext_bytes || value->shared_secret_bytes ||
        !value->keypair || !value->sign || !value->verify) {
        dlclose(module);
        module = NULL;
        return PQ_UNAVAILABLE;
    }
    algorithm = value;
    return PQ_OK;
}

static int keygen(unsigned char **pub, size_t *pub_len, unsigned char **priv, size_t *priv_len) {
    if (!algorithm || !pub || !pub_len || !priv || !priv_len) return PQ_INTERNAL;
    *pub = NULL;
    *priv = NULL;
    *pub_len = *priv_len = 0;
    unsigned char *pk = malloc(NGCC_PUBLIC_BYTES);
    unsigned char *sk = malloc(NGCC_PRIVATE_BYTES);
    if (!pk || !sk || algorithm->keypair(pk, NGCC_PUBLIC_BYTES, sk, NGCC_PRIVATE_BYTES) != NGCC_OK) {
        pq_clear_free(pk, NGCC_PUBLIC_BYTES);
        pq_clear_free(sk, NGCC_PRIVATE_BYTES);
        return PQ_INTERNAL;
    }
    *pub = pk;
    *priv = sk;
    *pub_len = NGCC_PUBLIC_BYTES;
    *priv_len = NGCC_PRIVATE_BYTES;
    return PQ_OK;
}

static int load_key(const unsigned char *bytes, size_t length, int private_key, void **output) {
    if (!output) return PQ_INTERNAL;
    *output = NULL;
    if (!algorithm || !bytes || (private_key != 0 && private_key != 1) ||
        length != (private_key ? NGCC_PRIVATE_BYTES : NGCC_PUBLIC_BYTES)) return PQ_BAD_KEY;
    ngcc_key *key = calloc(1, sizeof(*key));
    if (!key) return PQ_INTERNAL;
    key->bytes = malloc(length);
    if (!key->bytes) { free(key); return PQ_INTERNAL; }
    memcpy(key->bytes, bytes, length);
    key->length = length;
    key->private_key = private_key;
    *output = key;
    return PQ_OK;
}

static void free_key(void *opaque) {
    ngcc_key *key = opaque;
    if (!key) return;
    pq_clear_free(key->bytes, key->length);
    pq_clear_free((unsigned char *)key, sizeof(*key));
}

static int sign_message(void *opaque, const unsigned char *msg, size_t msg_len, unsigned char *sig, size_t cap, size_t *actual, uint64_t *ns) {
    ngcc_key *key = opaque;
    if (!actual || !ns) return PQ_INTERNAL;
    *actual = 0;
    *ns = 0;
    if (!key || !key->private_key) return PQ_BAD_KEY;
    if (msg_len > 4096) return PQ_LIMIT;
    if (!sig || cap < NGCC_SIGNATURE_BYTES || (msg_len && !msg)) return PQ_INTERNAL;
    static const unsigned char empty = 0;
    uint64_t start = pq_clock_ns();
    int status = algorithm->sign(sig, cap, actual, msg_len ? msg : &empty, msg_len, key->bytes, key->length);
    *ns = pq_clock_ns() - start;
    if (status != NGCC_OK || !*actual || *actual > NGCC_SIGNATURE_BYTES) {
        memset(sig, 0, cap);
        *actual = 0;
        return PQ_INTERNAL;
    }
    return PQ_OK;
}

static int verify_message(void *opaque, const unsigned char *msg, size_t msg_len, const unsigned char *sig, size_t sig_len, int *valid, uint64_t *ns) {
    ngcc_key *key = opaque;
    if (!valid || !ns) return PQ_INTERNAL;
    *valid = 0;
    *ns = 0;
    if (!key || key->private_key) return PQ_BAD_KEY;
    if (msg_len > 4096) return PQ_LIMIT;
    if ((msg_len && !msg) || !sig) return PQ_INTERNAL;
    if (!sig_len || sig_len > NGCC_SIGNATURE_BYTES) return PQ_OK;
    static const unsigned char empty = 0;
    uint64_t start = pq_clock_ns();
    int status = algorithm->verify(sig, sig_len, msg_len ? msg : &empty, msg_len, key->bytes, key->length);
    *ns = pq_clock_ns() - start;
    if (status == NGCC_OK) *valid = 1;
    else if (status != NGCC_ERR_INVALID) return PQ_INTERNAL;
    return PQ_OK;
}

static const pq_adapter adapter = {
    .algorithm = NGCC_ALGORITHM_ID, .parameter = NGCC_PARAMETER_ID, .implementation = NGCC_IMPLEMENTATION_ID,
    .public_format = "ngcc-raw-v1", .private_format = "ngcc-raw-v1", .signature_format = "ngcc-raw-v1",
    .public_capacity = NGCC_PUBLIC_BYTES, .private_capacity = NGCC_PRIVATE_BYTES, .signature_capacity = NGCC_SIGNATURE_BYTES,
    .init = initialize, .keygen = keygen, .load_key = load_key, .free_key = free_key,
    .sign = sign_message, .verify = verify_message,
};

const pq_adapter *pq_find_adapter(const pq_task *task) {
    if (!strcmp(task->algorithm, adapter.algorithm) && !strcmp(task->parameter, adapter.parameter) &&
        !strcmp(task->implementation, adapter.implementation)) return &adapter;
    return NULL;
}
