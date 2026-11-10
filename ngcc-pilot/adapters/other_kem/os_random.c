#include "os_random.h"
#include <errno.h>
#include "../../../native/compat/random.h"

void ngcc_other_secure_zero(void *data, size_t length) {
    volatile unsigned char *p = data;
    while (length--) *p++ = 0;
}

int ngcc_os_random(uint8_t *out, size_t length) {
    size_t done = 0;
    if (out == NULL && length != 0) return -1;
    while (done < length) {
        size_t chunk = length - done;
        if (chunk > 1048576u) chunk = 1048576u;
        ssize_t count = getrandom(out + done, chunk, 0);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) {
            ngcc_other_secure_zero(out, length);
            return -1;
        }
        done += (size_t)count;
    }
    return 0;
}
