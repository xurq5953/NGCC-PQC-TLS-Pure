/* Test-only linker wrapper. The production native binary never links this. */
#define _POSIX_C_SOURCE 200809L
#include <openssl/rand.h>

#include <errno.h>
#include <limits.h>
#include <stdlib.h>

int __real_RAND_bytes(unsigned char *buffer, int length);

int __wrap_RAND_bytes(unsigned char *buffer, int length)
{
    static unsigned long calls;
    const char *setting = getenv("PQFIN_TEST_FAIL_RAND_AT");
    char *end = NULL;
    unsigned long target = 0;

    ++calls;
    if (setting != NULL && setting[0] != '\0') {
        errno = 0;
        target = strtoul(setting, &end, 10);
        if (errno == 0 && end != setting && *end == '\0' && target == calls)
            return 0;
    }
    return __real_RAND_bytes(buffer, length);
}
