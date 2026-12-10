<script setup lang="ts">
import { watch } from 'vue';
import { useEcharts } from '@/hooks/common/echarts';
import type { ECOption } from '@/hooks/common/echarts';
import { caseSignatureLabel } from '@/service/pqc/benchmark-analysis';
import type { Case } from '@/service/pqc/benchmark-api';
const props = defineProps<{ rows: Case[]; metric: string; title: string }>();
const escape = (text: string) =>
  text.replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]!);
function options(): ECOption {
  return {
    tooltip: {
      trigger: 'axis',
      confine: true,
      extraCssText:
        'max-width: min(340px, calc(100% - 16px)); box-sizing: border-box; white-space: normal; line-height: 1.6;',
      axisPointer: { type: 'shadow' },
      formatter: params => {
        const points = Array.isArray(params) ? params : [params];
        const index = points[0]?.dataIndex ?? -1;
        const row = props.rows[index];
        if (!row) return '';
        return [
          `<div style="font-weight:600;margin-bottom:4px">#${index + 1} · ${escape(caseSignatureLabel(row))}</div>`,
          `<div style="margin-bottom:6px">${escape(row.key_establishment_id)}<br />${escape(row.tls_authentication_id)} / ${escape(row.network_profile_id)}</div>`,
          ...points.map(point => {
            const value =
              typeof point.value === 'number' ? point.value.toLocaleString('zh-CN', { maximumFractionDigits: 3 }) : '—';
            return `<div>${escape(String(point.seriesName ?? ''))}：<strong>${escape(value)} ms</strong></div>`;
          })
        ].join('');
      }
    },
    legend: { data: ['P50', 'P95'] },
    grid: { left: 65, right: 25, top: 42, bottom: 36 },
    xAxis: {
      type: 'category',
      data: props.rows.map((_, index) => String(index + 1)),
      axisLabel: { interval: 0, rotate: 0, fontSize: 12 }
    },
    yAxis: { type: 'value', name: 'ms' },
    series: ['p50', 'p95'].map((key, index) => ({
      name: index ? 'P95' : 'P50',
      type: 'bar',
      barMaxWidth: 30,
      barGap: '15%',
      barCategoryGap: '40%',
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
