/* AddressSanitizer regression for the exact upstream memory defects.
 * Compile each algorithm separately; never write keys or secrets to stdout. */
#include "ngcc_adapter.h"
#include "api.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef NGCC_AIGIS_ENC
extern const ngcc_algorithm_v1 *ngcc_aigis_enc_i_get_v1(void);
#define GETTER ngcc_aigis_enc_i_get_v1
#else
extern const ngcc_algorithm_v1 *ngcc_aigis_sig_i_get_v1(void);
#define GETTER ngcc_aigis_sig_i_get_v1
#endif

int main(void) {
    const ngcc_algorithm_v1 *a = GETTER();
    uint8_t *pk = calloc(a->public_key_bytes, 1);
    uint8_t *sk = calloc(a->secret_key_bytes, 1);
    assert(pk && sk);
    assert(a->keypair(pk, a->public_key_bytes, sk, a->secret_key_bytes) == 0);
#ifdef NGCC_AIGIS_ENC
    uint8_t *ct = calloc(a->ciphertext_bytes, 1);
    uint8_t *ss = calloc(a->shared_secret_bytes, 1);
    uint8_t *ss2 = calloc(a->shared_secret_bytes, 1);
    uint8_t *ss3 = calloc(a->shared_secret_bytes, 1);
    uint8_t rnd[16] = {1,2,3,4};
    assert(ct && ss && ss2 && ss3);
    for (int i = 0; i < 32; i++) {
        assert(a->encaps(ct, a->ciphertext_bytes, ss, a->shared_secret_bytes, pk, a->public_key_bytes) == 0);
        assert(a->decaps(ss2, a->shared_secret_bytes, ct, a->ciphertext_bytes, sk, a->secret_key_bytes) == 0);
        assert(memcmp(ss, ss2, a->shared_secret_bytes) == 0);
        ct[(i * 29) % a->ciphertext_bytes] ^= 1;
        assert(a->decaps(ss2, a->shared_secret_bytes, ct, a->ciphertext_bytes, sk, a->secret_key_bytes) == 0);
        assert(a->decaps(ss3, a->shared_secret_bytes, ct, a->ciphertext_bytes, sk, a->secret_key_bytes) == 0);
        assert(memcmp(ss, ss2, a->shared_secret_bytes) != 0);
        assert(memcmp(ss2, ss3, a->shared_secret_bytes) == 0);
        /* Exercise the legacy deterministic entry point too: its original
         * kr[SEED_BYTES] buffer was smaller than H2's 2*SEED_BYTES output. */
        rnd[0] = (uint8_t)i;
        assert(mdkem_enc(pk, rnd, ss, ct) == 0);
        assert(a->decaps(ss2, a->shared_secret_bytes, ct, a->ciphertext_bytes, sk, a->secret_key_bytes) == 0);
        assert(memcmp(ss, ss2, a->shared_secret_bytes) == 0);
    }
    free(ct); free(ss); free(ss2); free(ss3);
    puts("{\"kind\":\"kem\",\"status\":\"passed\",\"roundtrips\":32,\"implicit_rejections\":32,\"deterministic_helper_roundtrips\":32}");
#else
    uint8_t msg[33] = {42};
    uint8_t *sig = calloc(a->signature_bytes_max, 1);
    assert(sig);
    size_t n = 0;
    assert(a->sign(sig, a->signature_bytes_max, &n, msg, sizeof(msg), sk, a->secret_key_bytes) == 0);
    assert(a->verify(sig, n, msg, sizeof(msg), pk, a->public_key_bytes) == 0);
    /* A different message reaches the allocated-buffer failure path. */
    msg[0] ^= 1;
    for (int i = 0; i < 128; i++)
        assert(a->verify(sig, n, msg, sizeof(msg), pk, a->public_key_bytes) == -1);
    msg[0] ^= 1;
    for (unsigned i = 17; i < 256; i++) {
        sig[1952] = (uint8_t)i;
        assert(a->verify(sig, n, msg, sizeof(msg), pk, a->public_key_bytes) == -1);
    }
    /* A length-less unpack_h must never see count=240, or truncated bytes. */
    memset(sig + 1952, 0xff, a->signature_bytes_max - 1952);
    sig[1952] = 16;
    assert(a->verify(sig, a->signature_bytes_max, msg, sizeof(msg), pk, a->public_key_bytes) == -1);
    for (size_t len = 0; len <= a->signature_bytes_max + 1; len++) {
        uint8_t *short_sig = calloc(len ? len : 1, 1);
        assert(short_sig);
        assert(a->verify(short_sig, len, msg, sizeof(msg), pk, a->public_key_bytes) == -1);
        free(short_sig);
    }
    free(sig);
    puts("{\"kind\":\"signature\",\"status\":\"passed\",\"bad_message_verifications\":128,\"malformed_counts\":240,\"exact_allocated_lengths\":2017}");
#endif
    free(pk); free(sk);
    return 0;
}
