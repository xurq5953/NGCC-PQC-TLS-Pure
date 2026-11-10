#ifndef NGCC_TEST_RAND_INTERPOSE_H
#define NGCC_TEST_RAND_INTERPOSE_H
#ifdef __APPLE__
#include <mach-o/dyld-interposing.h>
#include <openssl/rand.h>
int __wrap_RAND_bytes(unsigned char *buffer, int length);
static inline int __real_RAND_bytes(unsigned char *buffer, int length) { return RAND_bytes(buffer, length); }
DYLD_INTERPOSE(__wrap_RAND_bytes, RAND_bytes)
#else
int __real_RAND_bytes(unsigned char *buffer, int length);
#endif
#endif
