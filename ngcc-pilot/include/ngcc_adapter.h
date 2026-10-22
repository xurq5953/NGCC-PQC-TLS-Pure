#ifndef NGCC_ADAPTER_H
#define NGCC_ADAPTER_H

#include <stddef.h>
#include <stdint.h>

#define NGCC_ABI_VERSION 1u
#define NGCC_OK 0
#define NGCC_ERR_INVALID (-1)
#define NGCC_ERR_BUFFER (-2)
#define NGCC_ERR_INTERNAL (-3)
#define NGCC_ERR_UNSUPPORTED (-4)
#define NGCC_KIND_SIGNATURE 1u
#define NGCC_KIND_KEM 2u
#if defined(__GNUC__)
#define NGCC_EXPORT __attribute__((visibility("default")))
#else
#define NGCC_EXPORT
#endif

/* Byte-oriented, in-process ABI. All lengths and capacities are bytes.
 * Adapters return zero on success. Verify returns NGCC_ERR_INVALID for an
 * invalid signature. No allocation is transferred across this interface.
 * Each shared module exposes exactly one uniquely named descriptor getter;
 * every upstream symbol must remain hidden. The descriptor is immutable.
 * Runtime RNG must use OS entropy, never the deterministic KAT RNG.
 */
typedef struct ngcc_algorithm_v1 {
    uint32_t abi_version;
    uint32_t kind;
    const char *algorithm_id;
    const char *parameter_id;
    const char *implementation_id;
    size_t public_key_bytes;
    size_t secret_key_bytes;
    size_t signature_bytes_max;
    size_t ciphertext_bytes;
    size_t shared_secret_bytes;
    int (*keypair)(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap);
    int (*sign)(uint8_t *sig, size_t sig_cap, size_t *sig_len, const uint8_t *msg, size_t msg_len, const uint8_t *sk, size_t sk_len);
    int (*verify)(const uint8_t *sig, size_t sig_len, const uint8_t *msg, size_t msg_len, const uint8_t *pk, size_t pk_len);
    int (*encaps)(uint8_t *ct, size_t ct_cap, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pk_len);
    int (*decaps)(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t ct_len, const uint8_t *sk, size_t sk_len);
} ngcc_algorithm_v1;

typedef const ngcc_algorithm_v1 *(*ngcc_get_v1_fn)(void);

#endif
