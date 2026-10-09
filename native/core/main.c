#define _GNU_SOURCE
#include "files.h"
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
typedef struct { size_t actual,capacity; int valid; uint64_t sign,verify; } item;
static int reserved(const char *s){size_t n=strlen(s);return !strcmp(s,"result.json")||!strncmp(s,"task-",5)||(n>=5&&!strcmp(s+n-5,".meta"));}
static const char *error_code(int code){return code==PQ_LIMIT?"LIMIT_EXCEEDED":code==2?"NATIVE_INPUT_INVALID":code==3?"NATIVE_UNAVAILABLE":"NATIVE_FAILURE";}
static void event(const pq_task *t,const char *kind,unsigned seq,const char *reason){printf("{\"schema_version\":\"1.0.0\",\"task_id\":\"%s\",\"seq\":%u,\"event_type\":\"%s\",\"item_index\":null,\"reason_code\":",t->id,seq,kind);if(reason)printf("\"%s\"",reason);else printf("null");printf("}\n");fflush(stdout);}
static int result(int dir,const pq_task *t,int code,const item *items,size_t count,uint64_t elapsed){
    int exit_code=code==PQ_LIMIT?PQ_BAD_KEY:code;
    char *b=NULL;size_t n=0;FILE *f=open_memstream(&b,&n);if(!f)return PQ_INTERNAL;
    fprintf(f,"{\"schema_version\":\"1.0.0\",\"task_id\":\"%s\",\"operation\":\"%s\",\"algorithm_id\":\"%s\",\"parameter_set_id\":\"%s\",\"implementation_id\":\"%s\",\"status\":\"%s\",\"exit_code\":%d,\"items\":[",t->id,t->operation,t->algorithm,t->parameter,t->implementation,code?"ERROR":"PROCESSED",exit_code);
    for(size_t i=0;i<count;i++){const item *v=&items[i];int bench=!strcmp(t->operation,"benchmark"),signing=!strcmp(t->operation,"sign_batch");if(i)fputc(',',f);fprintf(f,"{\"message_ref\":");if(bench)fprintf(f,"null");else fprintf(f,"\"%s\"",t->messages[i]);fprintf(f,",\"signature_ref\":");if(bench)fprintf(f,"null");else fprintf(f,"\"%s\"",signing?t->outputs[i]:t->signatures[i]);fprintf(f,",\"valid\":");if(signing||bench)fprintf(f,"null");else fprintf(f,v->valid?"true":"false");fprintf(f,",\"signature_actual_length\":%zu,\"buffer_capacity\":%zu,\"sign_compute_ns\":",v->actual,v->capacity);
        if(signing||bench)fprintf(f,"%"PRIu64,v->sign);else fprintf(f,"null");fprintf(f,",\"verify_compute_ns\":");if(!signing&&v->verify)fprintf(f,"%"PRIu64,v->verify);else fprintf(f,"null");fprintf(f,",\"timing_reasons\":{\"sign_compute_ns\":%s,\"verify_compute_ns\":%s},\"reason_code\":%s}",signing||bench?"null":"\"NOT_MEASURED\"",signing||!v->verify?"\"NOT_MEASURED\"":"null",!signing&&!v->valid?"\"SIGNATURE_INVALID\"":"null");
    }
    fprintf(f,"],\"key_refs\":");if(!code&&!strcmp(t->operation,"keygen"))fprintf(f,"{\"public_key_ref\":\"%s\",\"private_key_ref\":\"%s\"}",t->outputs[0],t->outputs[1]);else fprintf(f,"null");fprintf(f,",\"shared_secret_match\":null,\"shared_secret_length\":null,\"native_wall_ms\":%.6f,\"native_wall_reason_code\":null,\"error\":",(double)elapsed/1000000.0);
    if(code)fprintf(f,"{\"error_code\":\"%s\",\"message\":\"Native task could not be completed\",\"field\":null}",error_code(code));else fprintf(f,"null");fprintf(f,"}\n");int e=fclose(f);if(!e)e=pq_write_file(dir,"result.json",(unsigned char *)b,n);free(b);return e?PQ_INTERNAL:exit_code;
}
static int fatal_directory=-1;
static const pq_task *fatal_task;
static uint64_t fatal_started;
static unsigned char created_outputs[PQ_MAX_ITEMS],created_metadata[2];
static void cleanup_created(int dir,const pq_task *task){
    for(size_t i=0;i<task->output_count;i++)if(created_outputs[i]){unlinkat(dir,task->outputs[i],0);created_outputs[i]=0;}
    for(size_t i=0;i<2;i++)if(created_metadata[i]){char name[PQ_MAX_REF+6];snprintf(name,sizeof(name),"%s.meta",task->outputs[i]);unlinkat(dir,name,0);created_metadata[i]=0;}
}
static void rng_failure_result(void){
    if(fatal_directory>=0&&fatal_task){cleanup_created(fatal_directory,fatal_task);result(fatal_directory,fatal_task,PQ_INTERNAL,NULL,0,pq_clock_ns()-fatal_started);event(fatal_task,"ERROR",1,"NATIVE_FAILURE");}
}
static int execute(int dir,const pq_task *t,const pq_adapter *a,item *items,size_t *count){
    unsigned char *pub=NULL,*priv=NULL,*key_bytes=NULL,*msg=NULL,*sig=NULL;size_t pub_len=0,priv_len=0,key_len=0,msg_len=0,sig_len=0;void *key=NULL,*public_key=NULL;int code=PQ_OK;memset(created_outputs,0,sizeof(created_outputs));memset(created_metadata,0,sizeof(created_metadata));*count=0;
    if(!strcmp(t->operation,"kem_roundtrip"))return PQ_UNAVAILABLE;
    code=a->init();if(code)goto done;
    if(!strcmp(t->operation,"keygen")||!strcmp(t->operation,"benchmark")){
        code=a->keygen(&pub,&pub_len,&priv,&priv_len);if(code)goto done;if(!pub||!priv||!pub_len||!priv_len||pub_len>a->public_capacity||priv_len>a->private_capacity){code=PQ_INTERNAL;goto done;}
        if(!strcmp(t->operation,"keygen")){
            code=pq_write_file(dir,t->outputs[0],pub,pub_len);if(!code){created_outputs[0]=1;code=pq_write_file(dir,t->outputs[1],priv,priv_len);}if(!code){created_outputs[1]=1;code=pq_write_metadata(dir,t->outputs[0],a,0,pub,pub_len,pub,pub_len);}if(!code){created_metadata[0]=1;code=pq_write_metadata(dir,t->outputs[1],a,1,priv,priv_len,pub,pub_len);}if(!code)created_metadata[1]=1;goto done;
        }
        code=a->load_key(priv,priv_len,1,&key);if(code)goto done;code=a->load_key(pub,pub_len,0,&public_key);if(code)goto done;
        static const unsigned char fixed[]="PQFIN-BENCHMARK-V1";sig=malloc(a->signature_capacity);if(!sig){code=PQ_INTERNAL;goto done;}uint64_t sign_total=0,verify_total=0;
        for(int i=-3;i<t->iterations;i++){uint64_t s=0,v=0;int valid=0;sig_len=0;code=a->sign(key,fixed,sizeof(fixed)-1,sig,a->signature_capacity,&sig_len,&s);if(code)goto done;if(!sig_len||sig_len>a->signature_capacity){code=PQ_INTERNAL;goto done;}code=a->verify(public_key,fixed,sizeof(fixed)-1,sig,sig_len,&valid,&v);if(code||!valid){code=PQ_INTERNAL;goto done;}if(i>=0){sign_total+=s;verify_total+=v;}}
        items[0]=(item){.actual=sig_len,.capacity=a->signature_capacity,.valid=1,.sign=sign_total,.verify=verify_total};*count=1;fprintf(stderr,"benchmark warmup=3 measured_iterations=%d message_bytes=%zu\n",t->iterations,sizeof(fixed)-1);goto done;
    }
    int signing=!strcmp(t->operation,"sign_batch");code=pq_read_file(dir,t->key,signing?a->private_capacity:a->public_capacity,&key_bytes,&key_len);if(code)goto done;code=pq_check_metadata(dir,t->key,a,signing,key_bytes,key_len);if(code)goto done;code=a->load_key(key_bytes,key_len,signing,&key);if(code)goto done;
    for(size_t i=0;i<t->message_count;i++){
        code=pq_read_file(dir,t->messages[i],4096,&msg,&msg_len);if(code)goto done;items[i].capacity=a->signature_capacity;items[i].valid=0;
        if(signing){sig=malloc(a->signature_capacity);if(!sig){code=PQ_INTERNAL;goto done;}code=a->sign(key,msg,msg_len,sig,a->signature_capacity,&sig_len,&items[i].sign);if(code)goto done;if(!sig_len||sig_len>a->signature_capacity){code=PQ_INTERNAL;goto done;}code=pq_write_file(dir,t->outputs[i],sig,sig_len);if(code)goto done;created_outputs[i]=1;}
        else {code=pq_read_file(dir,t->signatures[i],a->signature_capacity,&sig,&sig_len);if(code)goto done;code=a->verify(key,msg,msg_len,sig,sig_len,&items[i].valid,&items[i].verify);if(code)goto done;}
        items[i].actual=sig_len;pq_clear_free(msg,msg_len);msg=NULL;pq_clear_free(sig,signing?a->signature_capacity:sig_len);sig=NULL;*count=i+1;
    }
done:
    if(code)cleanup_created(dir,t);
    if(key)a->free_key(key);
    if(public_key)a->free_key(public_key);
    pq_clear_free(pub,pub_len);pq_clear_free(priv,priv_len);pq_clear_free(key_bytes,key_len);pq_clear_free(msg,msg_len);pq_clear_free(sig,sig?(!strcmp(t->operation,"verify_batch")?sig_len:a->signature_capacity):0);
    return code;
}
int main(int argc,char **argv){
    umask(077);uint64_t start=pq_clock_ns();if(argc!=5||strcmp(argv[1],"--task")||strcmp(argv[3],"--out")){fputs("Expected registered --task and --out arguments\n",stderr);return 2;}
    char task_ref[PQ_MAX_REF+1];int dir=pq_open_workspace(argv[2],argv[4],task_ref,sizeof(task_ref));if(dir<0){fputs("Controlled workspace check failed\n",stderr);return 2;}
    pq_task *task=calloc(1,sizeof(*task));item *items=calloc(PQ_MAX_ITEMS,sizeof(*items));unsigned char *bytes=NULL;size_t n=0,count=0;int code=2;
    if(!task||!items){code=4;goto end;}code=pq_read_file(dir,task_ref,1048576,&bytes,&n);if(code){fputs("Task read failed\n",stderr);goto end;}if(!pq_parse_task(bytes,n,task)){code=2;fputs("Task validation failed\n",stderr);goto end;}
    for(size_t i=0;i<task->output_count;i++){struct stat s;if(strlen(task->outputs[i])>PQ_MAX_REF-5||reserved(task->outputs[i])||!strcmp(task->outputs[i],task_ref)||!fstatat(dir,task->outputs[i],&s,AT_SYMLINK_NOFOLLOW)){fputs("Output reference check failed\n",stderr);goto end;}}
    struct stat prior;if(!fstatat(dir,"result.json",&prior,AT_SYMLINK_NOFOLLOW)){fputs("Result already exists\n",stderr);goto end;}
    fatal_directory=dir;fatal_task=task;fatal_started=start;pq_set_rng_failure_handler(rng_failure_result);
    event(task,"STARTED",0,NULL);const pq_adapter *adapter=pq_find_adapter(task);code=adapter?execute(dir,task,adapter,items,&count):3;
    if(code)count=0;
    const char *reason=code?error_code(code):NULL;code=result(dir,task,code,items,count,pq_clock_ns()-start);event(task,code?"ERROR":"RESULT_WRITTEN",1,code?(reason?reason:"NATIVE_FAILURE"):NULL);
end:
    pq_clear_free(bytes,n);free(items);free(task);close(dir);return code==PQ_LIMIT?PQ_BAD_KEY:code;
}
