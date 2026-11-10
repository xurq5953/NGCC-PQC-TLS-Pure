#include "ngcc_adapter.h"
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "../../../../native/compat/random.h"

#ifdef NGCC_ICCS_RNG
#include "drng.h"
DRNG_ctx drng_algorithm __attribute__((weak));
#endif

static pthread_mutex_t operation_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_once_t descriptor_once = PTHREAD_ONCE_INIT;
static ngcc_algorithm_v1 descriptor;

static int seed_rng(void) {
#ifdef NGCC_ICCS_RNG
    unsigned char seed[48];
    size_t offset = 0;
    while (offset < sizeof(seed)) {
        ssize_t received = getrandom(seed + offset, sizeof(seed) - offset, 0);
        if (received <= 0) return NGCC_ERR_INTERNAL;
        offset += (size_t)received;
    }
    int rc = init_random_number(&drng_algorithm, seed, sizeof(seed));
    memset(seed, 0, sizeof(seed));
    return rc == 0 ? NGCC_OK : NGCC_ERR_INTERNAL;
#else
    return NGCC_OK;
#endif
}

#ifdef NGCC_SIGNATURE
extern unsigned long long sig_get_pk_len_bytes(void);
extern unsigned long long sig_get_sk_len_bytes(void);
extern unsigned long long sig_get_sn_len_bytes(void);
extern int sig_keygen(unsigned char *, unsigned long long *, unsigned char *, unsigned long long *);
extern int sig_sign(unsigned char *, unsigned long long, unsigned char *, unsigned long long, unsigned char *, unsigned long long *);
extern int sig_verify(unsigned char *, unsigned long long, unsigned char *, unsigned long long, unsigned char *, unsigned long long);
#define PK_BYTES sig_get_pk_len_bytes
#define SK_BYTES sig_get_sk_len_bytes
#define KEYGEN sig_keygen
#else
extern unsigned long long kem_get_pk_len_bytes(void);
extern unsigned long long kem_get_sk_len_bytes(void);
extern unsigned long long kem_get_ct_len_bytes(void);
extern unsigned long long kem_get_ss_len_bytes(void);
extern int kem_keygen(unsigned char *, unsigned long long *, unsigned char *, unsigned long long *);
extern int kem_enc(unsigned char *, unsigned long long, unsigned char *, unsigned long long *, unsigned char *, unsigned long long *);
extern int kem_dec(unsigned char *, unsigned long long, unsigned char *, unsigned long long, unsigned char *, unsigned long long *);
#define PK_BYTES kem_get_pk_len_bytes
#define SK_BYTES kem_get_sk_len_bytes
#define KEYGEN kem_keygen
#endif

static int keypair(uint8_t *pk, size_t pk_cap, uint8_t *sk, size_t sk_cap) {
    if (!pk || !sk) return NGCC_ERR_INVALID;
    if (pk_cap < descriptor.public_key_bytes || sk_cap < descriptor.secret_key_bytes) return NGCC_ERR_BUFFER;
    unsigned long long p = descriptor.public_key_bytes, s = descriptor.secret_key_bytes;
    pthread_mutex_lock(&operation_lock);
    int rc = seed_rng();
    if (!rc) rc = KEYGEN(pk, &p, sk, &s);
    pthread_mutex_unlock(&operation_lock);
    return rc == 0 && p == descriptor.public_key_bytes && s == descriptor.secret_key_bytes ? NGCC_OK : NGCC_ERR_INTERNAL;
}

#ifdef NGCC_SIGNATURE
static int sign_msg(uint8_t *sig, size_t cap, size_t *length, const uint8_t *msg, size_t msg_len, const uint8_t *sk, size_t sk_len) {
    if (!sig || !length || !sk || (!msg && msg_len) || sk_len != descriptor.secret_key_bytes) return NGCC_ERR_INVALID;
    if (cap < descriptor.signature_bytes_max) return NGCC_ERR_BUFFER;
#ifdef NGCC_SIGNATURE_MESSAGE_LENGTH
    if (msg_len > SIZE_MAX - descriptor.signature_bytes_max) return NGCC_ERR_INVALID;
    size_t signed_capacity = descriptor.signature_bytes_max + msg_len;
    unsigned char *signed_message = calloc(signed_capacity, 1);
    if (!signed_message) return NGCC_ERR_INTERNAL;
    unsigned long long produced = signed_capacity;
#else
    unsigned long long produced = cap;
#endif
    pthread_mutex_lock(&operation_lock);
    int rc = seed_rng();
    if (!rc) rc = sig_sign((unsigned char *)sk, sk_len, (unsigned char *)msg, msg_len,
#ifdef NGCC_SIGNATURE_MESSAGE_LENGTH
                          signed_message,
#else
                          sig,
#endif
                          &produced);
    pthread_mutex_unlock(&operation_lock);
#ifdef NGCC_SIGNATURE_MESSAGE_LENGTH
    if (!rc && produced == signed_capacity) memcpy(sig, signed_message, descriptor.signature_bytes_max);
    free(signed_message);
    if (rc || produced != signed_capacity) return NGCC_ERR_INTERNAL;
    produced = descriptor.signature_bytes_max;
#endif
    if (rc || produced > cap) return NGCC_ERR_INTERNAL;
    *length = produced;
    return NGCC_OK;
}

static int verify_msg(const uint8_t *sig, size_t sig_len, const uint8_t *msg, size_t msg_len, const uint8_t *pk, size_t pk_len) {
    if (!sig || !pk || (!msg && msg_len) || pk_len != descriptor.public_key_bytes || sig_len > descriptor.signature_bytes_max) return NGCC_ERR_INVALID;
    if (sig_len != descriptor.signature_bytes_max) return NGCC_ERR_INVALID;
#ifdef NGCC_SIGNATURE_MESSAGE_LENGTH
    if (sig_len != descriptor.signature_bytes_max || msg_len > SIZE_MAX - sig_len) return NGCC_ERR_INVALID;
    unsigned char *signed_message = malloc(sig_len + msg_len);
    unsigned char *message = malloc(msg_len ? msg_len : 1);
    if (!signed_message || !message) { free(signed_message); free(message); return NGCC_ERR_INTERNAL; }
    memcpy(signed_message, sig, sig_len);
    if (msg_len) { memcpy(signed_message + sig_len, msg, msg_len); memcpy(message, msg, msg_len); }
#endif
    pthread_mutex_lock(&operation_lock);
#ifdef NGCC_SIGNATURE_MESSAGE_LENGTH
    int rc = sig_verify((unsigned char *)pk, pk_len, signed_message, sig_len + msg_len, message, msg_len);
#else
    int rc = sig_verify((unsigned char *)pk, pk_len, (unsigned char *)sig, sig_len, (unsigned char *)msg, msg_len);
#endif
    pthread_mutex_unlock(&operation_lock);
#ifdef NGCC_SIGNATURE_MESSAGE_LENGTH
    free(signed_message);
    free(message);
#endif
    return rc == 0 ? NGCC_OK : NGCC_ERR_INVALID;
}
#else
static int encaps(uint8_t *ct, size_t ct_cap, uint8_t *ss, size_t ss_cap, const uint8_t *pk, size_t pk_len) {
    if (!ct || !ss || !pk || pk_len != descriptor.public_key_bytes) return NGCC_ERR_INVALID;
    if (ct_cap < descriptor.ciphertext_bytes || ss_cap < descriptor.shared_secret_bytes) return NGCC_ERR_BUFFER;
    unsigned long long c = ct_cap, s = ss_cap;
    pthread_mutex_lock(&operation_lock);
    int rc = seed_rng();
    if (!rc) rc = kem_enc((unsigned char *)pk, pk_len, ss, &s, ct, &c);
    pthread_mutex_unlock(&operation_lock);
    return rc == 0 && c == descriptor.ciphertext_bytes && s == descriptor.shared_secret_bytes ? NGCC_OK : NGCC_ERR_INTERNAL;
}

static int decaps(uint8_t *ss, size_t ss_cap, const uint8_t *ct, size_t ct_len, const uint8_t *sk, size_t sk_len) {
    if (!ss || !ct || !sk || ct_len != descriptor.ciphertext_bytes || sk_len != descriptor.secret_key_bytes) return NGCC_ERR_INVALID;
    if (ss_cap < descriptor.shared_secret_bytes) return NGCC_ERR_BUFFER;
    unsigned long long s = ss_cap;
    pthread_mutex_lock(&operation_lock);
    int rc = kem_dec((unsigned char *)sk, sk_len, (unsigned char *)ct, ct_len, ss, &s);
    pthread_mutex_unlock(&operation_lock);
    return rc == 0 && s == descriptor.shared_secret_bytes ? NGCC_OK : NGCC_ERR_INVALID;
}
#endif

static void init_descriptor(void) {
    descriptor.abi_version = NGCC_ABI_VERSION;
    descriptor.algorithm_id = NGCC_ALGORITHM;
    descriptor.parameter_id = NGCC_PARAMETER;
    descriptor.implementation_id = NGCC_IMPLEMENTATION;
    descriptor.public_key_bytes = PK_BYTES();
    descriptor.secret_key_bytes = SK_BYTES();
    descriptor.keypair = keypair;
#ifdef NGCC_SIGNATURE
    descriptor.kind = NGCC_KIND_SIGNATURE;
    descriptor.signature_bytes_max = sig_get_sn_len_bytes();
    descriptor.sign = sign_msg;
    descriptor.verify = verify_msg;
#else
    descriptor.kind = NGCC_KIND_KEM;
    descriptor.ciphertext_bytes = kem_get_ct_len_bytes();
    descriptor.shared_secret_bytes = kem_get_ss_len_bytes();
    descriptor.encaps = encaps;
    descriptor.decaps = decaps;
#endif
}

NGCC_EXPORT const ngcc_algorithm_v1 *NGCC_GETTER(void) {
    pthread_once(&descriptor_once, init_descriptor);
    return &descriptor;
}
