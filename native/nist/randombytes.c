#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include "../compat/random.h"

/* The algorithm packages' deterministic KAT RNGs are never linked. */
#ifdef NIST_SLHDSA
void randombytes(uint8_t *out, unsigned long long n) {
#else
void randombytes(uint8_t *out, size_t n) {
#endif
    while (n) {
        ssize_t got = getrandom(out, n, 0);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) abort();
        out += got;
        n -= (size_t)got;
    }
}

void OQS_randombytes(uint8_t *out, size_t n) { randombytes(out, n); }
