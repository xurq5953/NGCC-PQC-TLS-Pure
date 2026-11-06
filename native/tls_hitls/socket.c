/* Socket I/O and all TLS/PKI operations run in openHiTLS. The Python caller
 * owns the TCP fd and implements only HTTP framing and benchmark routing. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "bsl_uio.h"
#include "crypt_algid.h"
#include "crypt_eal_init.h"
#include "crypt_eal_provider.h"
#include "hitls.h"
#include "hitls_cert.h"
#include "hitls_cert_init.h"
#include "hitls_config.h"
#include "hitls_crypt_init.h"
#include "hitls_error.h"
#include "hitls_pki_cert.h"
#include "hitls_pki_x509.h"
#include "hitls_session.h"
#include "hitls_sni.h"

typedef struct {
    HITLS_Config *config;
    HITLS_Ctx *ctx;
    BSL_UIO *uio;
} Socket;

typedef struct {
    uint16_t protocol, group, signature, cipher;
    int reused;
    uint8_t leaf[32];
} Peer;

int ngcc_hitls_init(const char *provider) {
    int ret = CRYPT_EAL_Init(CRYPT_EAL_INIT_ALL);
    if (ret == 0 && provider != NULL) ret = CRYPT_EAL_ProviderLoad(NULL, BSL_SAL_LIB_FMT_OFF, provider, NULL, NULL);
    if (ret == 0) ret = HITLS_CertMethodInit();
    if (ret == 0) HITLS_CryptMethodInit();
    return ret;
}

static void release(Socket *sock) {
    if (sock == NULL) return;
    HITLS_Free(sock->ctx);
    BSL_UIO_Free(sock->uio);
    HITLS_CFG_FreeConfig(sock->config);
    free(sock);
}

static int negotiated(Socket *sock, bool server, const char *hostname, Peer *peer) {
    HITLS_Ctx *ctx = sock->ctx;
    HITLS_SignHashAlgo scheme;
    bool reused = false;
    int ret = HITLS_GetNegotiatedVersion(ctx, &peer->protocol);
    if (ret == 0) ret = HITLS_GetNegotiateGroup(ctx, &peer->group);
    if (ret == 0) ret = HITLS_CFG_GetCipherSuite(HITLS_GetCurrentCipher(ctx), &peer->cipher);
    if (ret == 0) ret = server ? HITLS_GetLocalSignScheme(ctx, &scheme) : HITLS_GetPeerSignScheme(ctx, &scheme);
    if (ret != 0) return ret;
    peer->signature = (uint16_t)scheme;
    ret = HITLS_IsSessionReused(ctx, &reused);
    peer->reused = reused;
    if (ret != 0 || server) return ret;
    HITLS_ERROR verified = HITLS_SUCCESS;
    ret = HITLS_GetVerifyResult(ctx, &verified);
    if (ret != 0 || verified != HITLS_SUCCESS) return ret != 0 ? ret : (int)verified;
    HITLS_X509_Cert *cert = (HITLS_X509_Cert *)HITLS_GetPeerCertificate(ctx);
    if (cert == NULL) return HITLS_NULL_INPUT;
    uint32_t len = sizeof(peer->leaf);
    ret = HITLS_X509_VerifyHostname(cert, 0, hostname, (uint32_t)strlen(hostname));
    if (ret == 0) ret = HITLS_X509_CertDigest(cert, CRYPT_MD_SHA256, peer->leaf, &len);
    HITLS_X509_CertFree(cert);
    return ret;
}

int ngcc_hitls_connect(int fd, int server, uint16_t group, uint16_t scheme, uint16_t cipher, const char *ca,
                       const char *cert, const char *key, const char *hostname, Socket **out, Peer *peer) {
    Socket *sock = calloc(1, sizeof(*sock));
    if (sock == NULL) return HITLS_MEMALLOC_FAIL;
    sock->config = HITLS_CFG_ProviderNewTLS13Config(NULL, NULL);
    if (sock->config == NULL) {
        release(sock);
        return HITLS_MEMALLOC_FAIL;
    }
    int ret = HITLS_CFG_SetGroups(sock->config, &group, 1);
    if (ret == 0) ret = HITLS_CFG_SetSignature(sock->config, &scheme, 1);
    if (ret == 0) ret = HITLS_CFG_SetCipherSuites(sock->config, &cipher, 1);
    if (ret == 0) ret = HITLS_CFG_SetMaxCertList(sock->config, 4 * 1024 * 1024);
    if (ret == 0) ret = HITLS_CFG_SetTicketNums(sock->config, 0);
    if (ret == 0 && server) ret = HITLS_CFG_LoadCertFile(sock->config, cert, TLS_PARSE_FORMAT_PEM);
    if (ret == 0 && server) ret = HITLS_CFG_LoadKeyFile(sock->config, key, TLS_PARSE_FORMAT_PEM);
    if (ret == 0 && !server) ret = HITLS_CFG_LoadVerifyFile(sock->config, ca);
    if (ret == 0 && !server) ret = HITLS_CFG_SetVerifyNoneSupport(sock->config, false);
    if (ret == 0 && !server) ret = HITLS_CFG_SetServerName(sock->config, (uint8_t *)hostname, (uint32_t)strlen(hostname));
    if (ret == 0) {
        sock->ctx = HITLS_New(sock->config);
        sock->uio = BSL_UIO_New(BSL_UIO_TcpMethod());
        if (sock->ctx == NULL || sock->uio == NULL) ret = HITLS_MEMALLOC_FAIL;
    }
    if (ret == 0) ret = BSL_UIO_Ctrl(sock->uio, BSL_UIO_SET_FD, (int32_t)sizeof(fd), &fd);
    if (ret == 0) ret = HITLS_SetUio(sock->ctx, sock->uio);
    if (ret == 0) ret = server ? HITLS_Accept(sock->ctx) : HITLS_Connect(sock->ctx);
    if (ret == 0) ret = negotiated(sock, server, hostname, peer);
    if (ret != 0) {
        release(sock);
        return ret;
    }
    *out = sock;
    return 0;
}

int ngcc_hitls_read(Socket *sock, uint8_t *data, uint32_t size, uint32_t *read_size) {
    int ret = HITLS_Read(sock->ctx, data, size, read_size);
    if (ret == HITLS_CM_LINK_CLOSED) {
        *read_size = 0;
        return 0;
    }
    return ret;
}

int ngcc_hitls_write(Socket *sock, const uint8_t *data, uint32_t size, uint32_t *written) {
    return HITLS_Write(sock->ctx, data, size, written);
}

void ngcc_hitls_close(Socket *sock) {
    if (sock != NULL) HITLS_Close(sock->ctx);
    release(sock);
}
