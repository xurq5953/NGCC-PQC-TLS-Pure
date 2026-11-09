/* One verified TLS connection, length-framed HTTP messages, no reconnect or retry. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <curl/curl.h>
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>
#include <unistd.h>

#define BOUND (1024U * 1024U)

static double clock_seconds(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1000000000.0;
}

static int wait_socket(curl_socket_t fd, short events, double deadline) {
    struct pollfd item = {.fd = fd, .events = events};
    int remaining = (int)((deadline - clock_seconds()) * 1000);
    return remaining > 0 && poll(&item, 1, remaining) > 0;
}

static int response_length(char *bytes, size_t size, size_t *total) {
    char *end = strstr(bytes, "\r\n\r\n");
    if (!end)
        return size > 16384 ? -1 : 0;
    size_t header_size = (size_t)(end - bytes) + 4;
    char *line = strstr(bytes, "\r\n");
    size_t length = 0;
    int found = 0;
    while (line && line < end) {
        line += 2;
        if (!strncasecmp(line, "Transfer-Encoding:", 18))
            return -1;
        if (!strncasecmp(line, "Content-Length:", 15)) {
            char *number = line + 15, *tail;
            while (*number == ' ')
                number++;
            if (*number < '0' || *number > '9' || found++)
                return -1;
            errno = 0;
            unsigned long parsed = strtoul(number, &tail, 10);
            if (errno || parsed > BOUND || strncmp(tail, "\r\n", 2))
                return -1;
            length = parsed;
        }
        line = strstr(line, "\r\n");
    }
    if (!found || header_size + length > BOUND)
        return -1;
    *total = header_size + length;
    return 1;
}

static int exchange(CURL *curl, curl_socket_t fd, char *request, size_t length, char *response, size_t *received) {
    double deadline = clock_seconds() + 10;
    size_t sent = 0, target = 0;
    while (sent < length) {
        size_t done = 0;
        CURLcode code = curl_easy_send(curl, request + sent, length - sent, &done);
        if (code == CURLE_AGAIN) {
            if (!wait_socket(fd, POLLOUT, deadline))
                return 0;
        } else if (code != CURLE_OK || !done)
            return 0;
        sent += done;
    }
    *received = 0;
    while (!target || *received < target) {
        size_t done = 0;
        CURLcode code = curl_easy_recv(curl, response + *received, BOUND - *received, &done);
        if (code == CURLE_AGAIN) {
            if (!wait_socket(fd, POLLIN, deadline))
                return 0;
            continue;
        }
        if (code != CURLE_OK || !done || *received + done >= BOUND)
            return 0;
        *received += done;
        response[*received] = 0;
        if (!target && response_length(response, *received, &target) < 0)
            return 0;
        if (target && *received > target)
            return 0;
        if (clock_seconds() >= deadline)
            return 0;
    }
    return 1;
}

int main(int argc, char **argv) {
    if (argc != 5)
        return 2;
    signal(SIGPIPE, SIG_IGN);
    if (curl_global_init(CURL_GLOBAL_DEFAULT))
        return 2;
    CURL *curl = curl_easy_init();
    if (!curl)
        return 2;
    int result = 1;
    char *request = malloc(BOUND + 1), *response = malloc(BOUND + 1);
    if (!request || !response)
        goto cleanup;
#define OPTION(key, value)                                                                                                                                     \
    do {                                                                                                                                                       \
        if (curl_easy_setopt(curl, key, value) != CURLE_OK)                                                                                                    \
            goto cleanup;                                                                                                                                      \
    } while (0)
    OPTION(CURLOPT_URL, argv[1]);
    OPTION(CURLOPT_CAINFO, argv[2]);
    OPTION(CURLOPT_SSL_EC_CURVES, argv[3]);
    OPTION(CURLOPT_TLS13_CIPHERS, argv[4]);
    OPTION(CURLOPT_SSLVERSION, (long)(CURL_SSLVERSION_TLSv1_3 | CURL_SSLVERSION_MAX_TLSv1_3));
    OPTION(CURLOPT_SSL_VERIFYPEER, 1L);
    OPTION(CURLOPT_SSL_VERIFYHOST, 2L);
    OPTION(CURLOPT_SSL_SESSIONID_CACHE, 0L);
    OPTION(CURLOPT_PROXY, "");
    OPTION(CURLOPT_CONNECTTIMEOUT, 10L);
    OPTION(CURLOPT_TIMEOUT, 15L);
    OPTION(CURLOPT_NOSIGNAL, 1L);
    OPTION(CURLOPT_HTTP_VERSION, (long)CURL_HTTP_VERSION_1_1);
    OPTION(CURLOPT_CONNECT_ONLY, 1L);
    CURLcode code = curl_easy_perform(curl);
    if (code != CURLE_OK) {
        fprintf(stderr, "TLS connection failed: %d\n", (int)code);
        goto cleanup;
    }
    curl_socket_t fd;
    if (curl_easy_getinfo(curl, CURLINFO_ACTIVESOCKET, &fd) != CURLE_OK)
        goto cleanup;
    uint32_t frame = 0;
    if (fwrite(&frame, 4, 1, stdout) != 1 || fflush(stdout))
        goto cleanup;
    for (int index = 0; index < 2000; index++) {
        if (fread(&frame, 4, 1, stdin) != 1) {
            result = feof(stdin) ? 0 : 1;
            break;
        }
        size_t length = ntohl(frame), received;
        if (!length || length > BOUND || fread(request, 1, length, stdin) != length)
            break;
        if (!exchange(curl, fd, request, length, response, &received))
            break;
        frame = htonl((uint32_t)received);
        if (fwrite(&frame, 4, 1, stdout) != 1 || fwrite(response, 1, received, stdout) != received || fflush(stdout))
            break;
    }
cleanup:
    free(request);
    free(response);
    curl_easy_cleanup(curl);
    curl_global_cleanup();
    return result;
}
