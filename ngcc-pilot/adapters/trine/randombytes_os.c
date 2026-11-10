#include <errno.h>
#include <stdint.h>
#include "../../../native/compat/random.h"
#include "randombytes.h"

/* Replaces the KAT's process-global deterministic generator. All failures are
 * propagated through the upstream API, which checks randombytes' return code.
 */
int randombytes(unsigned char *out, unsigned long long outlen)
{
    if (!out && outlen) return RANDOMBYTES_BAD_OUTPUT;
    if (outlen > SIZE_MAX) return RANDOMBYTES_BAD_LENGTH;
    while (outlen) {
        size_t chunk = outlen > 1048576u ? 1048576u : (size_t)outlen;
        ssize_t n = getrandom(out, chunk, 0);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return RANDOMBYTES_PROVIDER_FAILURE;
        out += (size_t)n;
        outlen -= (unsigned long long)n;
    }
    return RANDOMBYTES_SUCCESS;
}
