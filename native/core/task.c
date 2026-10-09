#include "pqfin.h"
#include <ctype.h>
#include <stdlib.h>
#include <string.h>

typedef struct { const unsigned char *p, *end; } parser;
static void ws(parser *p) { while (p->p < p->end && (*p->p==' '||*p->p=='\t'||*p->p=='\r'||*p->p=='\n')) ++p->p; }
static int eat(parser *p, unsigned char c) { ws(p); if(p->p==p->end||*p->p!=c)return 0; ++p->p; return 1; }
static int null_value(parser *p) { ws(p); if((size_t)(p->end-p->p)<4||memcmp(p->p,"null",4))return 0; p->p+=4;return 1; }
static int hex(unsigned char c) { if(c>='0'&&c<='9')return c-'0'; if(c>='a'&&c<='f')return c-'a'+10;if(c>='A'&&c<='F')return c-'A'+10;return -1; }
static int string(parser *p,char *dest,size_t cap) {
    size_t n=0; if(!eat(p,'"'))return 0;
    while(p->p<p->end){unsigned char c=*p->p++;
        if(c=='"'){dest[n]=0;return 1;}
        if(c=='\\'){
            if(p->p==p->end)return 0;
            c=*p->p++;
            if(c=='u'){unsigned value=0;if(p->end-p->p<4)return 0;for(int i=0;i<4;i++){int d=hex(*p->p++);if(d<0)return 0;value=value*16+(unsigned)d;}if(value<32||value>126)return 0;c=(unsigned char)value;}
            else if(c!='"'&&c!='\\'&&c!='/')return 0;
        }
        if(c<32||c>126||n+1>=cap)return 0;
        dest[n++]=(char)c;
    }return 0;
}
int pq_safe_ref(const char *s){size_t n=strlen(s);if(n<1||n>PQ_MAX_REF||strstr(s,".."))return 0;if(!((s[0]>='a'&&s[0]<='z')||(s[0]>='A'&&s[0]<='Z')||(s[0]>='0'&&s[0]<='9')))return 0;for(size_t i=0;i<n;i++)if(!((s[i]>='a'&&s[i]<='z')||(s[i]>='A'&&s[i]<='Z')||(s[i]>='0'&&s[i]<='9')||s[i]=='_'||s[i]=='-'||s[i]=='.'))return 0;return 1;}
static int id(const char *s){size_t n=strlen(s);if(n<1||n>64||!((s[0]>='a'&&s[0]<='z')||(s[0]>='0'&&s[0]<='9')))return 0;for(size_t i=0;i<n;i++)if(!((s[i]>='a'&&s[i]<='z')||(s[i]>='0'&&s[i]<='9')||s[i]=='_'||s[i]=='-'||s[i]=='.'))return 0;return 1;}
static int uuid(const char *s){if(strlen(s)!=36)return 0;for(int i=0;i<36;i++){if(i==8||i==13||i==18||i==23){if(s[i]!='-')return 0;}else if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return 0;}return 1;}
static int ref(parser *p,char *dest){ws(p);if(p->p<p->end&&*p->p=='n'){dest[0]=0;return null_value(p);}return string(p,dest,PQ_MAX_REF+1)&&pq_safe_ref(dest);}
static int refs(parser *p,char dest[PQ_MAX_ITEMS][PQ_MAX_REF+1],size_t *n){*n=0;if(!eat(p,'['))return 0;ws(p);if(p->p<p->end&&*p->p==']'){p->p++;return 1;}do{if(*n==PQ_MAX_ITEMS||!string(p,dest[*n],PQ_MAX_REF+1)||!pq_safe_ref(dest[*n]))return 0;(*n)++;ws(p);if(p->p<p->end&&*p->p==']'){p->p++;return 1;}}while(eat(p,','));return 0;}
static int number(parser *p,int *out){ws(p);if(p->p<p->end&&*p->p=='n'){*out=0;return null_value(p);}if(p->p==p->end||*p->p<'1'||*p->p>'9')return 0;int n=0;while(p->p<p->end&&isdigit(*p->p)){n=n*10+(*p->p++-'0');if(n>10000)return 0;}*out=n;return 1;}
static int distinct_outputs(const pq_task *t){for(size_t i=0;i<t->output_count;i++){if(!strcmp(t->outputs[i],t->key)||!strcmp(t->outputs[i],t->ciphertext))return 0;for(size_t j=0;j<i;j++)if(!strcmp(t->outputs[i],t->outputs[j]))return 0;for(size_t j=0;j<t->message_count;j++)if(!strcmp(t->outputs[i],t->messages[j]))return 0;for(size_t j=0;j<t->signature_count;j++)if(!strcmp(t->outputs[i],t->signatures[j]))return 0;}return 1;}
int pq_parse_task(const unsigned char *bytes,size_t size,pq_task *t){
    static const char *names[]={"schema_version","task_id","operation","algorithm_id","parameter_set_id","implementation_id","key_ref","message_refs","signature_refs","ciphertext_ref","output_refs","iterations"};
    parser p={bytes,bytes+size};unsigned seen=0;memset(t,0,sizeof(*t));if(size==0||size>1048576||!eat(&p,'{'))return 0;
    do{char key[32];int k=-1,ok=0;if(!string(&p,key,sizeof(key))||!eat(&p,':'))return 0;for(int i=0;i<12;i++)if(!strcmp(key,names[i]))k=i;if(k<0||(seen&(1u<<k)))return 0;seen|=1u<<k;
        switch(k){case 0:ok=string(&p,t->version,sizeof(t->version));break;case 1:ok=string(&p,t->id,sizeof(t->id));break;case 2:ok=string(&p,t->operation,sizeof(t->operation));break;case 3:ok=string(&p,t->algorithm,sizeof(t->algorithm));break;case 4:ok=string(&p,t->parameter,sizeof(t->parameter));break;case 5:ok=string(&p,t->implementation,sizeof(t->implementation));break;case 6:ok=ref(&p,t->key);break;case 7:ok=refs(&p,t->messages,&t->message_count);break;case 8:ok=refs(&p,t->signatures,&t->signature_count);break;case 9:ok=ref(&p,t->ciphertext);break;case 10:ok=refs(&p,t->outputs,&t->output_count);break;case 11:ok=number(&p,&t->iterations);break;}if(!ok)return 0;ws(&p);if(p.p<p.end&&*p.p=='}'){p.p++;break;}if(!eat(&p,','))return 0;
    }while(1);ws(&p);if(p.p!=p.end||seen!=4095||strcmp(t->version,"1.0.0")||!uuid(t->id)||!id(t->algorithm)||!id(t->parameter)||!id(t->implementation)||!distinct_outputs(t))return 0;
    if(!strcmp(t->operation,"keygen"))return !t->key[0]&&!t->ciphertext[0]&&!t->message_count&&!t->signature_count&&t->output_count==2&&!t->iterations;
    if(!strcmp(t->operation,"sign_batch"))return t->key[0]&&!t->ciphertext[0]&&t->message_count&&t->output_count==t->message_count&&!t->signature_count&&!t->iterations;
    if(!strcmp(t->operation,"verify_batch"))return t->key[0]&&!t->ciphertext[0]&&t->message_count&&t->signature_count==t->message_count&&!t->output_count&&!t->iterations;
    if(!strcmp(t->operation,"benchmark"))return !t->key[0]&&!t->ciphertext[0]&&!t->message_count&&!t->signature_count&&!t->output_count&&t->iterations;
    if(!strcmp(t->operation,"kem_roundtrip"))return !t->message_count&&!t->signature_count&&t->output_count<=1&&(!t->ciphertext[0]||t->key[0])&&!t->iterations;
    return 0;
}
