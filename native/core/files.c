#define _GNU_SOURCE
#include "files.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#ifndef PQFIN_RUNTIME_ROOT
#error PQFIN_RUNTIME_ROOT must be fixed by the controlled build
#endif
static int private_stat(const struct stat *s,int directory){return s->st_uid==getuid() && (directory ? S_ISDIR(s->st_mode) && (s->st_mode&0777)==0700 : S_ISREG(s->st_mode) && (s->st_mode&0777)==0600 && s->st_nlink==1);}
int pq_open_workspace(const char *task_path,const char *out,char *task_ref,size_t cap){
    char resolved[PATH_MAX];struct stat s;size_t prefix=strlen(PQFIN_RUNTIME_ROOT),n=strlen(out);
    if(n>=PATH_MAX||out[0]!='/'||!realpath(out,resolved)||strcmp(out,resolved)||strncmp(out,PQFIN_RUNTIME_ROOT,prefix)||out[prefix]!='/'||strncmp(task_path,out,n)||task_path[n]!='/')return -1;
    const char *r=task_path+n+1;if(!pq_safe_ref(r)||strlen(r)>=cap)return -1;
    int fd=open(out,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC);if(fd<0)return -1;
    if(fstat(fd,&s)||!private_stat(&s,1)){close(fd);return -1;}strcpy(task_ref,r);return fd;
}
int pq_read_file(int dir,const char *ref,size_t max,unsigned char **bytes,size_t *size){
    struct stat s;if(!pq_safe_ref(ref))return PQ_BAD_KEY;int fd=openat(dir,ref,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);if(fd<0)return PQ_BAD_KEY;
    if(fstat(fd,&s)||!private_stat(&s,0)||s.st_size<0){close(fd);return PQ_BAD_KEY;}
    if((uint64_t)s.st_size>max){close(fd);return PQ_LIMIT;}
    size_t n=(size_t)s.st_size;unsigned char *b=malloc(n?n:1);if(!b){close(fd);return PQ_INTERNAL;}size_t pos=0;
    while(pos<n){ssize_t r=read(fd,b+pos,n-pos);if(r<0&&errno==EINTR)continue;if(r<=0){pq_clear_free(b,n);close(fd);return PQ_BAD_KEY;}pos+=(size_t)r;}
    unsigned char tail;ssize_t r;do{r=read(fd,&tail,1);}while(r<0&&errno==EINTR);
    int close_status=close(fd);if(r!=0||close_status){pq_clear_free(b,n);return PQ_BAD_KEY;}*bytes=b;*size=n;return PQ_OK;
}
int pq_write_file(int dir,const char *ref,const unsigned char *bytes,size_t size){
    static unsigned counter=0;char temp[64];if(!pq_safe_ref(ref))return PQ_BAD_KEY;snprintf(temp,sizeof(temp),".pqfin-tmp-%ld-%u",(long)getpid(),counter++);
    int fd=openat(dir,temp,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);if(fd<0)return PQ_INTERNAL;size_t pos=0;int ok=1;
    while(pos<size){ssize_t n=write(fd,bytes+pos,size-pos);if(n<0&&errno==EINTR)continue;if(n<=0){ok=0;break;}pos+=(size_t)n;}
    if(fsync(fd))ok=0;
    if(close(fd))ok=0;
    /* link+unlink is atomic publication with no replacement of any existing
     * input/symlink/result. Files are private and regular throughout. */
    int published=0;if(ok){if(linkat(dir,temp,dir,ref,0))ok=0;else published=1;}if(unlinkat(dir,temp,0))ok=0;if(ok&&fsync(dir))ok=0;if(!ok&&published)unlinkat(dir,ref,0);return ok?PQ_OK:PQ_INTERNAL;
}
static int digest(const unsigned char *b,size_t n,char out[65]){unsigned char d[32];size_t length=sizeof(d);if(!EVP_Q_digest(NULL,"SHA256",NULL,b,n,d,&length)||length!=32)return 0;for(size_t i=0;i<32;i++)snprintf(out+i*2,3,"%02x",d[i]);return 1;}
int pq_write_metadata(int dir,const char *ref,const pq_adapter *a,int private_key,const unsigned char *key,size_t len,const unsigned char *pub,size_t pub_len){
    char name[PQ_MAX_REF+1],data[512],sha[65],public_sha[65];if(strlen(ref)>PQ_MAX_REF-5||!digest(key,len,sha)||!digest(pub,pub_len,public_sha))return PQ_INTERNAL;
    snprintf(name,sizeof(name),"%s.meta",ref);int n=snprintf(data,sizeof(data),"PQFINKEY1 %s %s %s %s %d %s %s\n",a->algorithm,a->parameter,a->implementation,private_key?a->private_format:a->public_format,private_key,sha,public_sha);
    if(n<0||(size_t)n>=sizeof(data))return PQ_INTERNAL;
    return pq_write_file(dir,name,(unsigned char *)data,(size_t)n);
}
int pq_check_metadata(int dir,const char *ref,const pq_adapter *a,int private_key,const unsigned char *key,size_t len){
    char name[PQ_MAX_REF+1],sha[65],prefix[384];unsigned char *data=NULL;size_t n=0;if(strlen(ref)>PQ_MAX_REF-5)return PQ_BAD_KEY;if(!digest(key,len,sha))return PQ_INTERNAL;snprintf(name,sizeof(name),"%s.meta",ref);
    int read_status=pq_read_file(dir,name,511,&data,&n);if(read_status)return read_status;
    int k=snprintf(prefix,sizeof(prefix),"PQFINKEY1 %s %s %s %s %d %s ",a->algorithm,a->parameter,a->implementation,private_key?a->private_format:a->public_format,private_key,sha);
    int ok=k>0&&(size_t)k+65==n&&!memcmp(data,prefix,(size_t)k)&&data[n-1]=='\n';if(ok)for(size_t i=(size_t)k;i<n-1;i++)if(!((data[i]>='0'&&data[i]<='9')||(data[i]>='a'&&data[i]<='f')))ok=0;
    if(ok&&!private_key&&memcmp(data+k,sha,64))ok=0;
    pq_clear_free(data,n);return ok?PQ_OK:PQ_BAD_KEY;
}
