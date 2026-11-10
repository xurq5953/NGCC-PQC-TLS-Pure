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

#ifdef __APPLE__
#include <mach-o/dyld-interposing.h>
#define NGCC_WRAP(name) ngcc_##name
#define NGCC_INTERPOSE(name) DYLD_INTERPOSE(ngcc_##name, name)
#else
#define NGCC_WRAP(name) name
#define NGCC_INTERPOSE(name)
#endif

enum operation { KEYGEN, SIGN, VERIFY, ENCAPS, DECAPS, DERIVE, OP_COUNT };
typedef struct {
    uint64_t ns[OP_COUNT];
    uint64_t cpu_ns[OP_COUNT];
    unsigned cpu_count[OP_COUNT];
    bool server;
    bool cpu_clock_error;
    bool cpu_unsupported;
    bool measuring;
} Stage;
static _Thread_local Stage *active;

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

#ifdef NGCC_CPU_TRACE
static uint64_t thread_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts) != 0) {
        active->cpu_clock_error = true;
        return 0;
    }
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static void emit_cpu(const Stage *stage, const unsigned char random[32], bool done) {
    char id[65], line[512];
    for (size_t i = 0; i < 32; ++i) snprintf(id + 2 * i, 3, "%02x", random[i]);
    int flags = stage->cpu_clock_error ? 1 : stage->cpu_unsupported ? 2 : 0;
    int n = snprintf(line, sizeof(line), "NGCC_CPU1 %s %s %d %d", id, stage->server ? "server" : "client", done, flags);
    for (int i = 0; i < OP_COUNT; ++i)
        n += snprintf(line + n, sizeof(line) - n, " %u %" PRIu64, stage->cpu_count[i], stage->cpu_ns[i]);
    line[n++] = '\n';
    if (write(STDERR_FILENO, line, (size_t)n) != n) return;
}
#endif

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

/* CPU and legacy wall observations have separate fields and clock domains. */
#define TIMED_TLS_CALL(name, category, has_output, cpu_scope, args) do { \
    __typeof__(&name) call = original(#name);                            \
    if (!active || active->measuring || !(has_output)) return call args; \
    active->measuring = true;                                          \
    bool collect_cpu = (cpu_scope);                                    \
    uint64_t wall_start = now_ns();                                    \
    uint64_t cpu_start = collect_cpu ? thread_ns() : 0;                 \
    int result = call args;                                            \
    int call_errno = errno;                                            \
    uint64_t cpu_end = collect_cpu ? thread_ns() : 0;                   \
    active->ns[category] += now_ns() - wall_start;                      \
    if (collect_cpu && result == NGCC_CALL_SUCCESS && cpu_end >= cpu_start && !active->cpu_clock_error) { \
        active->cpu_ns[category] += cpu_end - cpu_start;                \
        active->cpu_count[category]++;                                 \
    }                                                                 \
    active->measuring = false;                                         \
    errno = call_errno;                                                \
    return result;                                                    \
} while (0)
