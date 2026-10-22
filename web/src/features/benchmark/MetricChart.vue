<script setup lang="ts">
import { watch } from 'vue';
import { useEcharts } from '@/hooks/common/echarts';
import type { ECOption } from '@/hooks/common/echarts';
import { caseSignatureLabel } from '@/service/pqc/benchmark-analysis';
import type { Case } from '@/service/pqc/benchmark-api';
const props = defineProps<{ rows: Case[]; metric: string; title: string }>();
function options(): ECOption {
  return {
    tooltip: { trigger: 'axis' },
    legend: { data: ['P50', 'P95'] },
    grid: { left: 65, right: 25, top: 42, bottom: 100 },
    xAxis: {
      type: 'category',
      data: props.rows.map(
        item =>
          `${caseSignatureLabel(item)}\n${item.key_establishment_id}\n${item.tls_authentication_id} / ${item.network_profile_id}`
      ),
      axisLabel: { interval: 0, rotate: 22, fontSize: 10 }
    },
    yAxis: { type: 'value', name: 'ms' },
    series: ['p50', 'p95'].map((key, index) => ({
      name: index ? 'P95' : 'P50',
      type: 'bar',
      data: props.rows.map(item => {
        const value = item.summary.metrics[props.metric]?.[key as 'p50' | 'p95'];
        return typeof value === 'number' ? value : '-';
      })
    }))
  };
}
const { domRef, updateOptions } = useEcharts(options);
watch(
  () => [props.rows, props.metric],
  () => void updateOptions(() => options()),
  { deep: true }
);
</script>

<template>
  <section>
    <h3 class="mb-2 font-medium">{{ title }}</h3>
    <div ref="domRef" class="h-100 min-w-0" />
  </section>
</template>
