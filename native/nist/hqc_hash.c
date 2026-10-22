#include <stdlib.h>
#include "oqs/sha3.h"

void nist_sha3_init(nist_sha3_buffer *ctx) { ctx->data = NULL; ctx->len = 0; }

void nist_sha3_absorb(nist_sha3_buffer *ctx, const uint8_t *p, size_t n) {
    if (!n) return;
    if (n > SIZE_MAX - ctx->len) abort();
    uint8_t *next = realloc(ctx->data, ctx->len + n);
    if (!next) abort();
    ctx->data = next;
    memcpy(ctx->data + ctx->len, p, n);
    ctx->len += n;
}

void nist_sha3_release(nist_sha3_buffer *ctx) {
    if (ctx->data) memset(ctx->data, 0, ctx->len);
    free(ctx->data);
    nist_sha3_init(ctx);
}
