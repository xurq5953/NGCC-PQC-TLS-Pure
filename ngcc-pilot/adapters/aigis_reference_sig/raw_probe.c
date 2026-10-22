#include "api.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(void) {
    unsigned char *pk = malloc(SIG_PUBLICKEYBYTES), *sk = malloc(SIG_SECRETKEYBYTES), *sig = malloc(SIG_BYTES);
    unsigned char msg[128] = {1, 2, 3};
    unsigned long long len = 0;
    if (!pk || !sk || !sig) return 2;
    for (int i = 0; i < 8; i++) {
        int key = msig_keygen(pk, sk);
        printf("keypair %d rc=%d\n", i, key); fflush(stdout);
        msg[3] = (unsigned char)i;
        int signed_rc = msig_sign(sk, msg, sizeof(msg), sig, &len);
        printf("sign %d rc=%d length=%llu\n", i, signed_rc, len); fflush(stdout);
        int verified = msig_verf(pk, sig, len, msg, sizeof(msg));
        printf("verify %d rc=%d\n", i, verified); fflush(stdout);
        if (key || signed_rc || verified) return 1;
    }
    free(pk); free(sk); free(sig);
    return 0;
}
