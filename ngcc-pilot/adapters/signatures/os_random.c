#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "../../../native/compat/random.h"

static _Thread_local int failed;
void ngcc_rng_reset(void) { failed = 0; }
int ngcc_rng_failed(void) { return failed; }

static int os_random(uint8_t *out, size_t length) {
    size_t done = 0;
    while (done < length) {
        size_t request = length - done;
        if (request > 256) request = 256;
        ssize_t rc = getrandom(out + done, request, 0);
        if (rc < 0 && errno == EINTR) continue;
        if (rc <= 0) {
            failed = 1;
            memset(out, 0, length);
            return -1;
        }
        done += (size_t)rc;
    }
    return 0;
}

#ifdef NGCC_BIT
#include "drng.h"
DRNG_ctx drng_algorithm;
int get_random_number(DRNG_ctx *unused, unsigned char *out, unsigned long long bits) {
    (void)unused;
    if ((bits & 7) || bits / 8 > SIZE_MAX) { failed = 1; return -1; }
    return os_random(out, (size_t)(bits / 8));
}
#else
#include "randombytes.h"
#ifdef NGCC_DARTS
int randombytes(uint8_t *out, size_t length) { return os_random(out, length); }
#else
void randombytes(uint8_t *out, size_t length) { (void)os_random(out, length); }
#endif
#endif
