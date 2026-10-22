#ifndef NGCC_AIGIS_RANDOM_H
#define NGCC_AIGIS_RANDOM_H
void ngcc_aigis_rng_begin(void);
int ngcc_aigis_rng_failed(void);
void ngcc_aigis_wipe(void *ptr, unsigned long length);
#endif

