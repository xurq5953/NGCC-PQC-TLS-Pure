/* Only public-key calls inside the active handshake are timed. Each nonblocking
 * entry emits its deltas with the public ClientHello random for correlation. */
#include <dlfcn.h>
#include <errno.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

enum operation { KEYGEN, SIGN, VERIFY, ENCAPS, DECAPS, DERIVE, OP_COUNT };
typedef struct {
    uint64_t ns[OP_COUNT];
    bool measuring;
} Stage;
static _Thread_local Stage *active;

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static void emit_stage(const Stage *stage, const unsigned char random[32], bool done) {
    char id[65], line[256];
    for (size_t i = 0; i < 32; ++i) snprintf(id + 2 * i, 3, "%02x", random[i]);
    int n = snprintf(line, sizeof(line), "NGCC_STAGE1 %s %d", id, done);
    for (int i = 0; i < OP_COUNT; ++i)
        n += snprintf(line + n, sizeof(line) - n, " %" PRIu64, stage->ns[i]);
    line[n++] = '\n';
    if (write(STDERR_FILENO, line, (size_t)n) != n) return;
}

static void *original(const char *name) {
    void *function = dlsym(RTLD_NEXT, name);
    if (!function) abort();
    return function;
}

/* Ignore output-size queries and nested EVP/provider calls. Resolve the real
 * function before starting its clock. Always return the library's own status. */
#define TIMED_CALL(name, category, has_output, args) do {                 \
    __typeof__(&name) call = original(#name);                            \
    if (!active || active->measuring || !(has_output)) return call args; \
    active->measuring = true;                                            \
    uint64_t start = now_ns();                                           \
    int result = call args;                                              \
    active->ns[category] += now_ns() - start;                            \
    active->measuring = false;                                           \
    return result;                                                       \
} while (0)
