#ifndef PQFIN_FILES_H
#define PQFIN_FILES_H
#include <stddef.h>
#include "pqfin.h"
int pq_open_workspace(const char *task_path,const char *out,char *task_ref,size_t cap);
int pq_read_file(int dir,const char *ref,size_t max,unsigned char **bytes,size_t *size);
int pq_write_file(int dir,const char *ref,const unsigned char *bytes,size_t size);
int pq_write_metadata(int dir,const char *ref,const pq_adapter *a,int private_key,const unsigned char *key,size_t len,const unsigned char *public_key,size_t public_len);
int pq_check_metadata(int dir,const char *ref,const pq_adapter *a,int private_key,const unsigned char *key,size_t len);
#endif
