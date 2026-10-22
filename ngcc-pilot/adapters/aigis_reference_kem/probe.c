#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "api.h"
#include "os_random.h"

int main(void) {
    unsigned char *pk = malloc(KEM_PUBLICKEYBYTES);
    unsigned char *sk = malloc(KEM_SECRETKEYBYTES);
    unsigned char *ct = malloc(KEM_CIPHERTEXTBYTES);
    unsigned char *sent = malloc(KEM_BYTES);
    unsigned char *received = malloc(KEM_BYTES);
    if (!pk || !sk || !ct || !sent || !received) return 2;
    int passed = 0;
    for (int i = 0; i < 100; ++i) {
        ngcc_aigis_rng_begin();
        if (mkem_keygen(pk, sk) || mkem_enc(pk, sent, ct) || mkem_dec(sk, ct, received)) break;
        if (ngcc_aigis_rng_failed() || memcmp(sent, received, KEM_BYTES)) break;
        ++passed;
    }
    printf("{\"legitimate_roundtrips\":%d,\"total\":100,\"public_key_bytes\":%d,\"secret_key_bytes\":%d,\"ciphertext_bytes\":%d,\"shared_secret_bytes\":%d}\n",
           passed, KEM_PUBLICKEYBYTES, KEM_SECRETKEYBYTES, KEM_CIPHERTEXTBYTES, KEM_BYTES);
    ngcc_aigis_wipe(sk, KEM_SECRETKEYBYTES);
    ngcc_aigis_wipe(sent, KEM_BYTES);
    ngcc_aigis_wipe(received, KEM_BYTES);
    free(pk);
    free(sk);
    free(ct);
    free(sent);
    free(received);
    return passed == 100 ? 0 : 1;
}
