#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "../../../native/compat/random.h"

static _Thread_local int failed;
void ngcc_rng_reset(void) { failed = 0; }
int ngcc_rng_failed(void) { return failed; }
int ngcc_os_random(uint8_t *out, size_t length) {
    size_t done = 0;
    while (done < length) {
        ssize_t count = getrandom(out + done, length - done, 0);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) {
            failed = 1;
            memset(out, 0, length);
            return -1;
        }
        done += (size_t)count;
    }
    return 0;
}
#if defined(NGCC_QCTM) || defined(NGCC_WEAVER) || defined(NGCC_FLIT) || defined(NGCC_VIPER) || defined(NGCC_FROST)
int randombytes(unsigned char *out, unsigned long long length) { return length > SIZE_MAX ? -1 : ngcc_os_random(out, (size_t)length); }
#elif defined(NGCC_SCLOUD)
int randombytes(unsigned char *out, unsigned int length) { return ngcc_os_random(out, length); }
#else
void randombytes(unsigned char *out, size_t length) { (void)ngcc_os_random(out, length); }
#endif
uint32_t randombytes_uniform(uint32_t upper) {
    uint32_t value, minimum;
    if (upper < 2) return 0;
    minimum = (uint32_t)-upper % upper;
    do {
        if (ngcc_os_random((uint8_t *)&value, sizeof(value))) return 0;
    } while (value < minimum);
    return value % upper;
}
