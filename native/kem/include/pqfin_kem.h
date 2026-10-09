#ifndef PQFIN_KEM_H
#define PQFIN_KEM_H
#include "pqfin.h"

/* ABI v1 extension: secrets stay in the caller's private process memory.
 * All capacities are explicit; allocation/import are outside call timers.
 * Invalid-length ciphertext is input error; fixed-length implicit rejection
 * follows upstream semantics and does not become a fabricated valid flag. */
typedef struct pq_kem_adapter {
    const pq_adapter *key_descriptor;
    size_t ciphertext_capacity, secret_capacity;
    int (*init)(void);
    int (*keygen)(unsigned char **pub, size_t *pub_len,
                  unsigned char **priv, size_t *priv_len);
    int (*load_key)(const unsigned char *bytes, size_t len, int private_key, void **key);
    void (*free_key)(void *key);
    int (*encaps)(void *public_key, unsigned char *ciphertext, size_t capacity,
                  size_t *actual, unsigned char *secret, size_t secret_capacity,
                  size_t *secret_length, uint64_t *compute_ns);
    int (*decaps)(void *private_key, const unsigned char *ciphertext, size_t length,
                  unsigned char *secret, size_t capacity, size_t *actual,
                  uint64_t *compute_ns);
} pq_kem_adapter;
extern const pq_kem_adapter pq_mlkem_adapter;
#endif
