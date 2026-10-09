#define _POSIX_C_SOURCE 200809L
#include "pqfin.h"

#include <limits.h>
#include <openssl/rand.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

typedef union {
    max_align_t alignment;
    struct {
        size_t allocation_size;
        uint64_t marker;
    } metadata;
} checked_allocation;

#define ALLOCATION_MARKER UINT64_C(0x504146494749534d)

static void wipe(unsigned char *bytes, size_t length) {
    volatile unsigned char *cursor = bytes;
    while (bytes != NULL && length > 0) {
        *cursor++ = 0;
        length--;
    }
}

void randombytes(uint8_t *output, size_t length) {
    if (length == 0) {
        return;
    }
    if (output == NULL) {
        pq_rng_failure();
    }

    size_t offset = 0;
    while (offset < length) {
        size_t remaining = length - offset;
        int chunk = remaining > (size_t)INT_MAX ? INT_MAX : (int)remaining;
        if (RAND_bytes(output + offset, chunk) != 1) {
            wipe(output, length);
            pq_rng_failure();
        }
        offset += (size_t)chunk;
    }
}

void *pqmagic_checked_malloc(size_t length) {
    size_t allocation_size = length == 0 ? 1 : length;
    if (allocation_size > SIZE_MAX - sizeof(checked_allocation)) {
        pq_allocation_failure();
    }

    checked_allocation *allocation =
        malloc(sizeof(*allocation) + allocation_size);
    if (allocation == NULL) {
        pq_allocation_failure();
    }
    allocation->metadata.allocation_size = allocation_size;
    allocation->metadata.marker = ALLOCATION_MARKER;
    return allocation + 1;
}

void pqmagic_checked_free(void *pointer) {
    if (pointer == NULL) {
        return;
    }

    checked_allocation *allocation = (checked_allocation *)pointer - 1;
    if (allocation->metadata.marker != ALLOCATION_MARKER) {
        /* This function is only substituted for upstream allocations. A bad
         * pointer is an internal memory-management failure, never a signature
         * rejection. */
        pq_allocation_failure();
    }
    wipe((unsigned char *)pointer, allocation->metadata.allocation_size);
    wipe((unsigned char *)allocation, sizeof(*allocation));
    free(allocation);
}
