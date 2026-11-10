#ifndef NGCC_OS_RANDOM_H
#define NGCC_OS_RANDOM_H

#ifdef __APPLE__
#include <errno.h>
#include <stddef.h>
#include <sys/types.h>
#include <unistd.h>

/* getentropy is limited to 256 bytes per call; all failure handling remains
 * with the existing caller. Never substitute a deterministic fallback. */
static inline ssize_t ngcc_getrandom(void *out, size_t length, unsigned flags) {
    (void)flags;
    size_t count = length > 256 ? 256 : length;
    if (getentropy(out, count) != 0) return -1;
    return (ssize_t)count;
}
#define getrandom ngcc_getrandom
#else
#include <sys/random.h>
#endif

#endif
