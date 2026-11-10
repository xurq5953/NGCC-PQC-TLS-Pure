#include "drng.h"
#include <errno.h>
#include <stdint.h>
#include <string.h>
#include "../../../native/compat/random.h"

DRNG_ctx drng_algorithm;
static _Thread_local int failed;
void ngcc_rng_reset(void) { failed = 0; }
int ngcc_rng_failed(void) { return failed; }
int get_random_number(DRNG_ctx *unused, unsigned char *out, unsigned long long bits) {
    (void)unused;
    if ((bits & 7) || bits / 8 > SIZE_MAX) { failed = 1; return -1; }
    size_t length = (size_t)(bits / 8), done = 0;
    while (done < length) {
        ssize_t count = getrandom(out + done, length - done, 0);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) { failed = 1; memset(out, 0, length); return -1; }
        done += (size_t)count;
    }
    return 0;
}
