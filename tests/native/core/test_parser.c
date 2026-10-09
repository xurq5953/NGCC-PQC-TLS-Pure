#include "pqfin.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned assertions=0;
static void check(int value){assertions++;if(!value){fprintf(stderr,"parser assertion %u failed\n",assertions);exit(1);}}
int main(void){
    const char *base="{\"schema_version\":\"1.0.0\",\"task_id\":\"11111111-1111-4111-8111-111111111111\",\"operation\":\"keygen\",\"algorithm_id\":\"ecdsa\",\"parameter_set_id\":\"p256-sha256\",\"implementation_id\":\"openssl-auto\",\"key_ref\":null,\"message_refs\":[],\"signature_refs\":[],\"ciphertext_ref\":null,\"output_refs\":[\"public-key\",\"private-key\"],\"iterations\":null}";
    pq_task *t=malloc(sizeof(*t));check(t!=NULL);size_t n=strlen(base);check(pq_parse_task((const unsigned char *)base,n,t));check(t->output_count==2);check(!strcmp(t->outputs[1],"private-key"));
    for(size_t i=0;i<n;i++)check(!pq_parse_task((const unsigned char *)base,i,t));
    char extra[2048];check(n+32<sizeof(extra));memcpy(extra,base,n);extra[n]='x';check(!pq_parse_task((unsigned char *)extra,n+1,t));memcpy(extra,base,n-1);strcpy(extra+n-1,",\"iterations\":null}");check(!pq_parse_task((unsigned char *)extra,strlen(extra),t));
    const char *bad[]={"../outside","/tmp/x","a/b","a\\b","a..b","-bad","_bad","a\n","a\r","a\t","",".hidden"};for(size_t i=0;i<sizeof(bad)/sizeof(bad[0]);i++)check(!pq_safe_ref(bad[i]));check(pq_safe_ref("public-key.123"));
    /* Arbitrary bounded bytes exercise parser failure paths, including escaped
     * delimiters and partial strings. Seed is test input only, never crypto RNG. */
    unsigned state=0x726f6f74;unsigned char fuzz[512];for(int r=0;r<20000;r++){for(size_t i=0;i<sizeof(fuzz);i++){state=state*1664525u+1013904223u;fuzz[i]=(unsigned char)(state>>24);}check(!pq_parse_task(fuzz,(size_t)(r%512),t));}
    free(t);printf("{\"assertions\":%u,\"skipped\":0}\n",assertions);return 0;
}
