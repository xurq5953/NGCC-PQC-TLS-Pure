#define _POSIX_C_SOURCE 200809L
#include "pqfin.h"
#include <stdlib.h>
#include <stdio.h>
#include <time.h>
static void (*rng_failure_handler)(void);
void pq_set_rng_failure_handler(void (*handler)(void)){rng_failure_handler=handler;}
_Noreturn void pq_rng_failure(void){if(rng_failure_handler)rng_failure_handler();fputs("Native cryptographic randomness failed\n",stderr);fflush(stderr);_Exit(PQ_INTERNAL);}
_Noreturn void pq_allocation_failure(void){if(rng_failure_handler)rng_failure_handler();fputs("Native memory allocation failed\n",stderr);fflush(stderr);_Exit(PQ_INTERNAL);}
uint64_t pq_clock_ns(void){struct timespec t;if(clock_gettime(CLOCK_MONOTONIC,&t))abort();return (uint64_t)t.tv_sec*1000000000u+(uint64_t)t.tv_nsec;}
void pq_clear_free(unsigned char *ptr,size_t len){if(ptr){volatile unsigned char *p=ptr;while(len--)*p++=0;free(ptr);}}
