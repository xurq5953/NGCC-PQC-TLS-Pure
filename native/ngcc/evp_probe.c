#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/err.h>
#include <openssl/crypto.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define REQUIRE(x) do { if (!(x)) { fprintf(stderr, "EVP check failed at line %d\n", __LINE__); ERR_print_errors_fp(stderr); goto done; } } while (0)

/* Exercise the actual provider and its DER/PEM key management, never just dlsym.
 * Private keys and shared secrets only live in process memory. */
int main(int argc, char **argv) {
    int result = 1;
    EVP_PKEY_CTX *gen = NULL, *enc = NULL, *dec = NULL;
    EVP_PKEY *key = NULL, *public_key = NULL, *private_key = NULL;
    BIO *pub = NULL, *priv = NULL;
    EVP_MD_CTX *sign = NULL, *verify = NULL;
    unsigned char *output = NULL, *ss1 = NULL, *ss2 = NULL;
    size_t n = 0, n1 = 0, n2 = 0;
    unsigned char message[] = "NGCC provider interoperability and CertificateVerify message";
    REQUIRE(argc == 4);
    REQUIRE((gen = EVP_PKEY_CTX_new_from_name(NULL, argv[2], NULL)) != NULL);
    REQUIRE(EVP_PKEY_keygen_init(gen) > 0 && EVP_PKEY_generate(gen, &key) > 0);
    REQUIRE((pub = BIO_new(BIO_s_mem())) && (priv = BIO_new(BIO_s_mem())));
    REQUIRE(PEM_write_bio_PUBKEY(pub, key) > 0 && PEM_write_bio_PrivateKey(priv, key, NULL, NULL, 0, NULL, NULL) > 0);
    REQUIRE((public_key = PEM_read_bio_PUBKEY(pub, NULL, NULL, NULL)) != NULL);
    REQUIRE((private_key = PEM_read_bio_PrivateKey(priv, NULL, NULL, NULL)) != NULL);
    if (!strcmp(argv[1], "signature")) {
        REQUIRE((sign = EVP_MD_CTX_new()) && (verify = EVP_MD_CTX_new()));
        REQUIRE(EVP_DigestSignInit_ex(sign, NULL, NULL, NULL, NULL, private_key, NULL) > 0);
        REQUIRE(EVP_DigestSign(sign, NULL, &n, message, sizeof(message)) > 0);
        REQUIRE((output = OPENSSL_malloc(n)) != NULL);
        REQUIRE(EVP_DigestSign(sign, output, &n, message, sizeof(message)) > 0);
        REQUIRE(n <= (size_t)strtoull(argv[3], NULL, 10));
        REQUIRE(EVP_DigestVerifyInit_ex(verify, NULL, NULL, NULL, NULL, public_key, NULL) > 0);
        REQUIRE(EVP_DigestVerify(verify, output, n, message, sizeof(message)) == 1);
        message[0] ^= 1;
        REQUIRE(EVP_DigestVerify(verify, output, n, message, sizeof(message)) != 1);
    } else {
        REQUIRE((enc = EVP_PKEY_CTX_new_from_pkey(NULL, public_key, NULL)) != NULL);
        REQUIRE((dec = EVP_PKEY_CTX_new_from_pkey(NULL, private_key, NULL)) != NULL);
        REQUIRE(EVP_PKEY_encapsulate_init(enc, NULL) > 0 && EVP_PKEY_decapsulate_init(dec, NULL) > 0);
        REQUIRE(EVP_PKEY_encapsulate(enc, NULL, &n, NULL, &n1) > 0);
        REQUIRE(n1 == (size_t)strtoull(argv[3], NULL, 10));
        REQUIRE((output = OPENSSL_malloc(n)) && (ss1 = OPENSSL_malloc(n1)) && (ss2 = OPENSSL_malloc(n1)));
        REQUIRE(EVP_PKEY_encapsulate(enc, output, &n, ss1, &n1) > 0);
        n2 = n1;
        REQUIRE(EVP_PKEY_decapsulate(dec, ss2, &n2, output, n) > 0);
        REQUIRE(n1 == n2 && CRYPTO_memcmp(ss1, ss2, n1) == 0);
    }
    puts("EVP key generation, PEM roundtrip, primitive and length checks: PASS");
    result = 0;
done:
    OPENSSL_clear_free(ss1, n1);
    OPENSSL_clear_free(ss2, n2);
    OPENSSL_free(output);
    EVP_MD_CTX_free(sign); EVP_MD_CTX_free(verify);
    EVP_PKEY_CTX_free(enc); EVP_PKEY_CTX_free(dec); EVP_PKEY_CTX_free(gen);
    EVP_PKEY_free(public_key); EVP_PKEY_free(private_key); EVP_PKEY_free(key);
    BIO_free(pub); BIO_free(priv);
    return result;
}
