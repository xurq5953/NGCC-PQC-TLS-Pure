#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include "../../../native/compat/random.h"

void randombytes(uint8_t *out, size_t n) {
    while (n) {
        ssize_t done = getrandom(out, n, 0);
        if (done < 0 && errno == EINTR) continue;
        if (done <= 0) abort();
        out += done;
        n -= (size_t)done;
    }
}
int rand_bytes(uint8_t *out, size_t n) { randombytes(out, n); return 0; }

#ifdef NGCC_SIG_API
#include "drng.h"
/* Only the submission API's context type is retained. No ICCS DRNG code is linked. */
DRNG_ctx drng_algorithm;
int get_random_number(DRNG_ctx *unused, uint8_t *out, unsigned long long bits) {
    (void)unused;
    randombytes(out, (bits + 7) / 8);
    if (bits % 8) out[bits / 8] &= (uint8_t)(0xffu << (8u - bits % 8));
    return 0;
}
#endif
