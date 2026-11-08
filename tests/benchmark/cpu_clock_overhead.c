/* Empty timing bracket calibration; compile and run only in WSL/Linux. */
#include <stdint.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static int compare(const void *left, const void *right) {
    uint64_t a = *(const uint64_t *)left, b = *(const uint64_t *)right;
    return (a > b) - (a < b);
}

int main(void) {
    uint64_t values[10000];
    for (size_t i = 0; i < 10000; ++i) {
        struct timespec a, b;
        if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &a) || clock_gettime(CLOCK_THREAD_CPUTIME_ID, &b)) return 1;
        values[i] = (uint64_t)(b.tv_sec - a.tv_sec) * 1000000000 + b.tv_nsec - a.tv_nsec;
    }
    qsort(values, 10000, sizeof(values[0]), compare);
    printf("{\"count\":10000,\"empty_bracket_p50_ns\":%" PRIu64 ",\"empty_bracket_p95_ns\":%" PRIu64 "}\n", values[4999], values[9499]);
    return 0;
}
