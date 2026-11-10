#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "../../../native/compat/random.h"
#include "randombytes.h"
#include "os_random.h"

static _Thread_local int entropy_failed;

void ngcc_aigis_rng_begin(void) { entropy_failed = 0; }
int ngcc_aigis_rng_failed(void) { return entropy_failed; }
void ngcc_aigis_wipe(void *ptr, unsigned long length) {
    volatile unsigned char *p = ptr;
    while (length--) *p++ = 0;
}

#ifdef NGCC_AIGIS_ENC
void randombytes(unsigned char *out, unsigned long long length) {
#else
void randombytes(unsigned char *out, size_t length) {
#endif
    while (length) {
        size_t chunk = length > 1048576u ? 1048576u : (size_t)length;
        ssize_t got = getrandom(out, chunk, 0);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) {
            entropy_failed = 1;
            memset(out, 0, (size_t)length);
            return;
        }
        out += (size_t)got;
        length -= (size_t)got;
    }
}

