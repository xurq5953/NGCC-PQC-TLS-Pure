#ifndef NGCC_OTHER_KEM_OS_RANDOM_H
#define NGCC_OTHER_KEM_OS_RANDOM_H
#include <stddef.h>
#include <stdint.h>
int ngcc_os_random(uint8_t *out, size_t length);
void ngcc_other_secure_zero(void *data, size_t length);
#endif
