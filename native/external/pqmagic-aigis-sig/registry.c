#include "pqfin.h"
#include <string.h>
extern const pq_adapter pq_aigis_adapter;
const pq_adapter *pq_find_adapter(const pq_task *task) {
    return !strcmp(task->algorithm, pq_aigis_adapter.algorithm)
        && !strcmp(task->parameter, pq_aigis_adapter.parameter)
        && !strcmp(task->implementation, pq_aigis_adapter.implementation)
        ? &pq_aigis_adapter : NULL;
}
