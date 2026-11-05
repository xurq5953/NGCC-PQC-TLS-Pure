#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include NGCC_NATIVE_API

#ifdef NGCC_SIGNATURE
unsigned long long sig_get_pk_len_bytes(void) { return CRYPTO_PUBLICKEYBYTES; }
unsigned long long sig_get_sk_len_bytes(void) { return CRYPTO_SECRETKEYBYTES; }
unsigned long long sig_get_sn_len_bytes(void) { return CRYPTO_BYTES; }
int sig_keygen(unsigned char *pk, unsigned long long *p, unsigned char *sk, unsigned long long *s) {
    int rc = crypto_sign_keypair(pk, sk);
    *p = CRYPTO_PUBLICKEYBYTES;
    *s = CRYPTO_SECRETKEYBYTES;
    return rc;
}
int sig_sign(unsigned char *sk, unsigned long long sk_len, unsigned char *m, unsigned long long ml, unsigned char *sig, unsigned long long *n) {
    (void)sk_len;
    size_t size = 0;
    int rc = crypto_sign_signature(sig, &size, m, ml, sk);
    *n = size;
    return rc;
}
int sig_verify(unsigned char *pk, unsigned long long pk_len, unsigned char *sig, unsigned long long n, unsigned char *m, unsigned long long ml) {
    (void)pk_len;
    return crypto_sign_verify(sig, n, m, ml, pk);
}
#else
unsigned long long kem_get_pk_len_bytes(void) { return CRYPTO_PUBLICKEYBYTES; }
unsigned long long kem_get_sk_len_bytes(void) { return CRYPTO_SECRETKEYBYTES; }
unsigned long long kem_get_ct_len_bytes(void) { return CRYPTO_CIPHERTEXTBYTES; }
unsigned long long kem_get_ss_len_bytes(void) { return CRYPTO_BYTES; }
int kem_keygen(unsigned char *pk, unsigned long long *p, unsigned char *sk, unsigned long long *s) {
    int rc = crypto_kem_keypair(pk, sk);
    *p = CRYPTO_PUBLICKEYBYTES;
    *s = CRYPTO_SECRETKEYBYTES;
    return rc;
}
int kem_enc(unsigned char *pk, unsigned long long pk_len, unsigned char *ss, unsigned long long *s, unsigned char *ct, unsigned long long *c) {
    (void)pk_len;
    int rc = crypto_kem_enc(ct, ss, pk);
    *s = CRYPTO_BYTES;
    *c = CRYPTO_CIPHERTEXTBYTES;
    return rc;
}
int kem_dec(unsigned char *sk, unsigned long long sk_len, unsigned char *ct, unsigned long long ct_len, unsigned char *ss, unsigned long long *s) {
    (void)sk_len;
    (void)ct_len;
    int rc = crypto_kem_dec(ss, ct, sk);
    *s = CRYPTO_BYTES;
    return rc;
}
#endif
