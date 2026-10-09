#define _GNU_SOURCE
#include "pqfin_kem.h"
#include "files.h"
#include <fcntl.h>
#include <inttypes.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int directory = -1;
static const pq_task *current_task;
static uint64_t started;
static unsigned char created[2], metadata[2];

/* A private commitment permits a later process to compare against the actual
 * encapsulation without serializing a shared secret. It is never a task/result
 * field and must travel only with server-owned ciphertext artifacts. */
#define KEM_COMMIT_PREFIX "PQFINKEM1 ml-kem 768 liboqs-auto liboqs-5a1a854b0dc9f2141bdc771c555ee60c37950183 "
static int hash_hex(const unsigned char *bytes,size_t length,char out[65]) {
    unsigned char digest[32];size_t n=32;
    if (!EVP_Q_digest(NULL,"SHA256",NULL,bytes,length,digest,&n)||n!=32) return PQ_INTERNAL;
    for (size_t i=0;i<32;i++) snprintf(out+2*i,3,"%02x",digest[i]);
    OPENSSL_cleanse(digest,sizeof(digest));return PQ_OK;
}
static int secret_commit(const unsigned char *pub,size_t pub_len,const unsigned char *ct,size_t ct_len,
                         const unsigned char *secret,size_t secret_len,char out[65]) {
    static const unsigned char domain[]="PQFIN-KEM-COMMIT-V1";
    unsigned char digest[32];unsigned int n=0;int code=PQ_INTERNAL;
    EVP_MD_CTX *ctx=EVP_MD_CTX_new();if (!ctx) return code;
    if (EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)&&EVP_DigestUpdate(ctx,domain,sizeof(domain))
        &&EVP_DigestUpdate(ctx,pub,pub_len)&&EVP_DigestUpdate(ctx,ct,ct_len)
        &&EVP_DigestUpdate(ctx,secret,secret_len)&&EVP_DigestFinal_ex(ctx,digest,&n)&&n==32) {
        for (size_t i=0;i<32;i++) snprintf(out+2*i,3,"%02x",digest[i]);code=PQ_OK;
    }
    EVP_MD_CTX_free(ctx);OPENSSL_cleanse(digest,sizeof(digest));return code;
}
static int write_commit_text(const char *ref,const char pub_sha[65],const char ct_sha[65],const char secret_sha[65]) {
    char name[PQ_MAX_REF+6],bytes[512];
    snprintf(name,sizeof(name),"%s.meta",ref);
    int n=snprintf(bytes,sizeof(bytes),KEM_COMMIT_PREFIX "%s %s %s\n",pub_sha,ct_sha,secret_sha);
    int code=n<0||(size_t)n>=sizeof(bytes)?PQ_INTERNAL:pq_write_file(directory,name,(unsigned char *)bytes,(size_t)n);
    OPENSSL_cleanse(bytes,sizeof(bytes));return code;
}
static int write_commit(const char *ref,const unsigned char *pub,size_t pub_len,const unsigned char *ct,size_t ct_len,
                        const unsigned char *secret,size_t secret_len) {
    char pub_sha[65],ct_sha[65],secret_sha[65];
    if (hash_hex(pub,pub_len,pub_sha)||hash_hex(ct,ct_len,ct_sha)||secret_commit(pub,pub_len,ct,ct_len,secret,secret_len,secret_sha)) return PQ_INTERNAL;
    int code=write_commit_text(ref,pub_sha,ct_sha,secret_sha);
    OPENSSL_cleanse(secret_sha,sizeof(secret_sha));return code;
}
static int read_commit(const char *ref,char pub_sha[65],char ct_sha[65],char secret_sha[65]) {
    char name[PQ_MAX_REF+6];unsigned char *bytes=NULL;size_t length=0;
    if (strlen(ref)>PQ_MAX_REF-5) return PQ_BAD_KEY;
    snprintf(name,sizeof(name),"%s.meta",ref);
    int code=pq_read_file(directory,name,511,&bytes,&length);if (code) return code;
    const size_t prefix=sizeof(KEM_COMMIT_PREFIX)-1;
    if (length!=prefix+195||memcmp(bytes,KEM_COMMIT_PREFIX,prefix)||bytes[length-1]!='\n'
        ||bytes[prefix+64]!=' '||bytes[prefix+129]!=' ') {code=PQ_BAD_KEY;goto done;}
    for (size_t i=prefix;i<length-1;i++) if (i!=prefix+64&&i!=prefix+129
        &&!((bytes[i]>='0'&&bytes[i]<='9')||(bytes[i]>='a'&&bytes[i]<='f'))) {code=PQ_BAD_KEY;goto done;}
    memcpy(pub_sha,bytes+prefix,64);pub_sha[64]=0;
    memcpy(ct_sha,bytes+prefix+65,64);ct_sha[64]=0;
    memcpy(secret_sha,bytes+prefix+130,64);secret_sha[64]=0;
done:pq_clear_free(bytes,length);return code;
}

static const char *reason(int code) {
    return code == PQ_LIMIT ? "LIMIT_EXCEEDED" : code == PQ_BAD_KEY ? "NATIVE_INPUT_INVALID"
        : code == PQ_UNAVAILABLE ? "NATIVE_UNAVAILABLE" : "NATIVE_FAILURE";
}
static void event(const char *kind, const char *error) {
    printf("{\"schema_version\":\"1.0.0\",\"task_id\":\"%s\",\"seq\":%d,\"event_type\":\"%s\",\"item_index\":null,\"reason_code\":",
        current_task->id, !strcmp(kind, "STARTED") ? 0 : 1, kind);
    if (error) printf("\"%s\"", error); else fputs("null", stdout);
    fputs("}\n", stdout); fflush(stdout);
}
static void rollback(void) {
    for (size_t i=0;i<current_task->output_count&&i<2;i++) {
        if (created[i]) { unlinkat(directory,current_task->outputs[i],0);created[i]=0; }
        if (metadata[i]) {
            char ref[PQ_MAX_REF+6];snprintf(ref,sizeof(ref),"%s.meta",current_task->outputs[i]);
            unlinkat(directory,ref,0);metadata[i]=0;
        }
    }
}
static int publish(int code, int match, size_t secret_length) {
    char *bytes=NULL;size_t length=0;FILE *stream=open_memstream(&bytes,&length);
    if (!stream) return PQ_INTERNAL;
    int exit_code=code==PQ_LIMIT?PQ_BAD_KEY:code;
    fprintf(stream,"{\"schema_version\":\"1.0.0\",\"task_id\":\"%s\",\"operation\":\"%s\",\"algorithm_id\":\"%s\",\"parameter_set_id\":\"%s\",\"implementation_id\":\"%s\",\"status\":\"%s\",\"exit_code\":%d,\"items\":[],\"key_refs\":",
        current_task->id,current_task->operation,current_task->algorithm,current_task->parameter,current_task->implementation,code?"ERROR":"PROCESSED",exit_code);
    if (!code&&!strcmp(current_task->operation,"keygen"))
        fprintf(stream,"{\"public_key_ref\":\"%s\",\"private_key_ref\":\"%s\"}",current_task->outputs[0],current_task->outputs[1]);
    else fputs("null",stream);
    fputs(",\"shared_secret_match\":",stream);
    if (!code&&!strcmp(current_task->operation,"kem_roundtrip")) fputs(match?"true":"false",stream); else fputs("null",stream);
    fputs(",\"shared_secret_length\":",stream);
    if (!code&&!strcmp(current_task->operation,"kem_roundtrip")) fprintf(stream,"%zu",secret_length); else fputs("null",stream);
    fprintf(stream,",\"native_wall_ms\":%.6f,\"native_wall_reason_code\":null,\"error\":",(double)(pq_clock_ns()-started)/1000000.0);
    if (code) fprintf(stream,"{\"error_code\":\"%s\",\"message\":\"Native KEM task could not be completed\",\"field\":null}",reason(code));
    else fputs("null",stream);
    fputs("}\n",stream);
    int error=fclose(stream);if (!error) error=pq_write_file(directory,"result.json",(unsigned char *)bytes,length);
    free(bytes);return error?PQ_INTERNAL:exit_code;
}
static void fatal_result(void) { rollback();publish(PQ_INTERNAL,0,0);event("ERROR","NATIVE_FAILURE"); }

static int execute(int *match, size_t *secret_length) {
    const pq_kem_adapter *adapter=&pq_mlkem_adapter;
    const pq_adapter *desc=adapter->key_descriptor;
    unsigned char *pub=NULL,*priv=NULL,*ciphertext=NULL,*first=NULL,*second=NULL;
    size_t pub_len=0,priv_len=0,ct_len=0,first_len=0,second_len=0;
    void *public_key=NULL,*private_key=NULL;uint64_t enc_ns=0,dec_ns=0;
    int code=adapter->init();if (code) goto done;
    if (strcmp(current_task->operation,"keygen")&&strcmp(current_task->operation,"kem_roundtrip")) {code=PQ_BAD_KEY;goto done;}
    if (current_task->key[0]) {
        code=pq_read_file(directory,current_task->key,desc->private_capacity,&priv,&priv_len);
        if (code) goto done;
        code=pq_check_metadata(directory,current_task->key,desc,1,priv,priv_len);if (code) goto done;
        if (priv_len!=2400) {code=PQ_BAD_KEY;goto done;}
        /* Bound to the frozen ML-KEM-768 raw encoding, confirmed in locked
         * upstream kem.c: pk is at sk+1152; this is not a generic extraction. */
        pub_len=1184;pub=malloc(pub_len);if (!pub) {code=PQ_INTERNAL;goto done;}
        memcpy(pub,priv+1152,pub_len);
    } else {code=adapter->keygen(&pub,&pub_len,&priv,&priv_len);if (code) goto done;}
    if (!pub||!priv||pub_len!=desc->public_capacity||priv_len!=desc->private_capacity) {code=PQ_INTERNAL;goto done;}
    if (!strcmp(current_task->operation,"keygen")) {
        code=pq_write_file(directory,current_task->outputs[0],pub,pub_len);if (code) goto done;created[0]=1;
        code=pq_write_file(directory,current_task->outputs[1],priv,priv_len);if (code) goto done;created[1]=1;
        for (size_t i=0;i<2;i++) {
            code=pq_write_metadata(directory,current_task->outputs[i],desc,(int)i,i?priv:pub,i?priv_len:pub_len,pub,pub_len);
            if (code) goto done;metadata[i]=1;
        }
        goto done;
    }
    code=adapter->load_key(pub,pub_len,0,&public_key);if (code) goto done;
    code=adapter->load_key(priv,priv_len,1,&private_key);if (code) goto done;
    ciphertext=malloc(adapter->ciphertext_capacity);first=malloc(adapter->secret_capacity);second=malloc(adapter->secret_capacity);
    if (!ciphertext||!first||!second) {code=PQ_INTERNAL;goto done;}
    if (current_task->ciphertext[0]) {
        char expected_pub[65],expected_ct[65],expected_secret[65],actual_pub[65],actual_ct[65],actual_secret[65];
        unsigned char *supplied=NULL;size_t supplied_len=0;
        code=read_commit(current_task->ciphertext,expected_pub,expected_ct,expected_secret);if (code) goto done;
        code=pq_read_file(directory,current_task->ciphertext,adapter->ciphertext_capacity,&supplied,&supplied_len);
        if (code) goto done;
        if (supplied_len!=adapter->ciphertext_capacity) {pq_clear_free(supplied,supplied_len);code=PQ_BAD_KEY;goto done;}
        /* Fixed-length altered ciphertext still reaches real ML-KEM implicit
         * rejection. Binding mismatches only affect match after decapsulation. */
        code=adapter->decaps(private_key,supplied,supplied_len,second,adapter->secret_capacity,&second_len,&dec_ns);
        if (!code) code=hash_hex(pub,pub_len,actual_pub);
        if (!code) code=hash_hex(supplied,supplied_len,actual_ct);
        if (!code) code=secret_commit(pub,pub_len,supplied,supplied_len,second,second_len,actual_secret);
        if (!code) {
            *match=(CRYPTO_memcmp(expected_pub,actual_pub,64)|CRYPTO_memcmp(expected_ct,actual_ct,64)
                    |CRYPTO_memcmp(expected_secret,actual_secret,64))==0;
            *secret_length=second_len;
            if (current_task->output_count) {
                code=pq_write_file(directory,current_task->outputs[0],supplied,supplied_len);
                if (!code) {created[0]=1;code=write_commit_text(current_task->outputs[0],expected_pub,expected_ct,expected_secret);if (!code) metadata[0]=1;}
            }
        }
        OPENSSL_cleanse(expected_secret,sizeof(expected_secret));OPENSSL_cleanse(actual_secret,sizeof(actual_secret));
        pq_clear_free(supplied,supplied_len);goto done;
    }
    code=adapter->encaps(public_key,ciphertext,adapter->ciphertext_capacity,&ct_len,first,adapter->secret_capacity,&first_len,&enc_ns);if (code) goto done;
    code=adapter->decaps(private_key,ciphertext,ct_len,second,adapter->secret_capacity,&second_len,&dec_ns);if (code) goto done;
    if (first_len!=32||second_len!=32||ct_len!=1088) {code=PQ_INTERNAL;goto done;}
    *match=CRYPTO_memcmp(first,second,first_len)==0;*secret_length=first_len;
    if (current_task->output_count) {
        code=pq_write_file(directory,current_task->outputs[0],ciphertext,ct_len);if (!code) created[0]=1;
        if (!code) {code=write_commit(current_task->outputs[0],pub,pub_len,ciphertext,ct_len,first,first_len);if (!code) metadata[0]=1;}
    }
    fprintf(stderr,"kem encaps_compute_ns=%"PRIu64" decaps_compute_ns=%"PRIu64"\n",enc_ns,dec_ns);
done:
    if (code) rollback();
    if (public_key) adapter->free_key(public_key);
    if (private_key) adapter->free_key(private_key);
    pq_clear_free(pub,pub_len);pq_clear_free(priv,priv_len);
    pq_clear_free(ciphertext,adapter->ciphertext_capacity);pq_clear_free(first,adapter->secret_capacity);pq_clear_free(second,adapter->secret_capacity);
    return code;
}
int main(int argc,char **argv) {
    umask(077);started=pq_clock_ns();
    if (argc!=5||strcmp(argv[1],"--task")||strcmp(argv[3],"--out")) return PQ_BAD_KEY;
    char task_ref[PQ_MAX_REF+1];directory=pq_open_workspace(argv[2],argv[4],task_ref,sizeof(task_ref));if (directory<0) return PQ_BAD_KEY;
    pq_task *task=calloc(1,sizeof(*task));unsigned char *bytes=NULL;size_t length=0;int code=PQ_BAD_KEY,match=0;size_t secret_length=0;
    if (!task) {code=PQ_INTERNAL;goto done;}
    code=pq_read_file(directory,task_ref,1048576,&bytes,&length);if (code) goto done;
    if (!pq_parse_task(bytes,length,task)) {code=PQ_BAD_KEY;goto done;}
    struct stat info;
    if (!fstatat(directory,"result.json",&info,AT_SYMLINK_NOFOLLOW)) {code=PQ_BAD_KEY;goto done;}
    for (size_t i=0;i<task->output_count;i++) {
        const char *ref=task->outputs[i];size_t n=strlen(ref);
        if (n>PQ_MAX_REF-5||!strcmp(ref,"result.json")||!strncmp(ref,"task-",5)||(n>=5&&!strcmp(ref+n-5,".meta"))||!strcmp(ref,task_ref)||!fstatat(directory,ref,&info,AT_SYMLINK_NOFOLLOW)) {code=PQ_BAD_KEY;goto done;}
    }
    current_task=task;pq_set_rng_failure_handler(fatal_result);event("STARTED",NULL);
    const pq_adapter *desc=pq_mlkem_adapter.key_descriptor;
    code=strcmp(task->algorithm,desc->algorithm)||strcmp(task->parameter,desc->parameter)||strcmp(task->implementation,desc->implementation)
        ?PQ_UNAVAILABLE:execute(&match,&secret_length);
    {int output=publish(code,match,secret_length);event(code?"ERROR":"RESULT_WRITTEN",code?reason(code):NULL);code=output;}
done:
    pq_clear_free(bytes,length);free(task);close(directory);return code==PQ_LIMIT?PQ_BAD_KEY:code;
}
