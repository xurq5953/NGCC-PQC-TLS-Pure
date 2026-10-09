#ifndef PQFIN_H
#define PQFIN_H
#include <stddef.h>
#include <stdint.h>
#define PQ_MAX_ITEMS 1000
#define PQ_MAX_REF 128
#define PQ_OK 0
#define PQ_BAD_KEY 2
#define PQ_UNAVAILABLE 3
#define PQ_INTERNAL 4
/* Internal glue-only status; process protocol normalizes it to exit 2. */
#define PQ_LIMIT 5

/* ABI v1: caller owns buffers; adapters never perform filesystem/network IO.
 * init/import/export/allocation are outside compute timers. Sign receives full
 * original bytes; ML-DSA uses pure mode/empty context. verify returns PQ_OK for
 * an invalid signature with *valid=0, PQ_INTERNAL for an execution failure. */
typedef struct pq_adapter {
    const char *algorithm, *parameter, *implementation;
    const char *public_format, *private_format, *signature_format;
    size_t public_capacity, private_capacity, signature_capacity;
    int (*init)(void);
    int (*keygen)(unsigned char **pub, size_t *pub_len,
                  unsigned char **priv, size_t *priv_len);
    int (*load_key)(const unsigned char *bytes, size_t len, int private_key, void **key);
    void (*free_key)(void *key);
    int (*sign)(void *key, const unsigned char *msg, size_t msg_len,
                unsigned char *sig, size_t capacity, size_t *actual, uint64_t *compute_ns);
    int (*verify)(void *key, const unsigned char *msg, size_t msg_len,
                  const unsigned char *sig, size_t sig_len, int *valid, uint64_t *compute_ns);
} pq_adapter;

typedef struct pq_task {
    char version[16], id[37], operation[32], algorithm[65], parameter[65], implementation[65];
    char key[PQ_MAX_REF + 1], ciphertext[PQ_MAX_REF + 1];
    char messages[PQ_MAX_ITEMS][PQ_MAX_REF + 1];
    char signatures[PQ_MAX_ITEMS][PQ_MAX_REF + 1];
    char outputs[PQ_MAX_ITEMS][PQ_MAX_REF + 1];
    size_t message_count, signature_count, output_count;
    int iterations;
} pq_task;
uint64_t pq_clock_ns(void);
void pq_clear_free(unsigned char *ptr, size_t len);
/* OQS RNG callback has a void ABI. Fail without returning uninitialized entropy.
 * Main installs a handler that publishes ERROR result before process exit 4. */
void pq_set_rng_failure_handler(void (*handler)(void));
_Noreturn void pq_rng_failure(void);
/* Same guarded fatal-result hook, with a distinct fixed diagnostic. */
_Noreturn void pq_allocation_failure(void);
int pq_parse_task(const unsigned char *bytes, size_t size, pq_task *task);
int pq_safe_ref(const char *s);
const pq_adapter *pq_find_adapter(const pq_task *task);
extern const pq_adapter pq_openssl_adapter;
extern const pq_adapter pq_liboqs_adapter;
#endif
