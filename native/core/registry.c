#include "pqfin.h"
#include <string.h>
const pq_adapter *pq_find_adapter(const pq_task *task){const pq_adapter *entries[]={&pq_openssl_adapter,&pq_liboqs_adapter};for(size_t i=0;i<sizeof(entries)/sizeof(entries[0]);i++){const pq_adapter *a=entries[i];if(!strcmp(a->algorithm,task->algorithm)&&!strcmp(a->parameter,task->parameter)&&!strcmp(a->implementation,task->implementation))return a;}return NULL;}
