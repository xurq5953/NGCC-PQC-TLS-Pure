<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import * as echarts from 'echarts/core';
import { BarChart } from 'echarts/charts';
import { AriaComponent, GridComponent, TooltipComponent } from 'echarts/components';
import { SVGRenderer } from 'echarts/renderers';
import type { EChartsCoreOption } from 'echarts/core';

defineOptions({ name: 'PqcExperimentChart' });

interface ChartRow {
  id: string;
  ordinal: number;
  signature: string;
  parameterSet: string;
  implementation: string;
  tls: string;
  value: number;
  color: string;
}

const props = defineProps<{
  rows: ChartRow[];
  metric: string;
  unit: string;
  logarithmic: boolean;
  description: string;
  locale: string;
}>();
const emit = defineEmits<{ select: [id: string] }>();
const chartElement = ref<HTMLElement>();
const height = computed(() => Math.max(330, props.rows.length * 52 + 72));
let instance: echarts.ECharts | null = null;
let observer: ResizeObserver | null = null;

echarts.use([BarChart, GridComponent, TooltipComponent, AriaComponent, SVGRenderer]);

function number(value: number): string {
  return value.toLocaleString(props.locale, { maximumFractionDigits: value < 1 ? 6 : 3 });
}

function render(): void {
  if (!instance || !chartElement.value) return;
  const narrow = chartElement.value.clientWidth < 560;
  const labelWidth = narrow ? 132 : 215;
  const option: EChartsCoreOption = {
    animation: false,
    aria: { enabled: true, label: { description: props.description } },
    grid: { left: labelWidth + 20, right: 60, top: 20, bottom: 42 },
    tooltip: {
      trigger: 'item',
      renderMode: 'richText',
      confine: true,
      borderWidth: 0,
      padding: [12, 14],
      formatter: (value: unknown) => {
        const datum = value as { dataIndex: number };
        const row = props.rows[datum.dataIndex];
        return row
          ? `#${row.ordinal}  ${row.signature}\n${row.implementation}\n${row.tls}\n${props.metric}: ${number(row.value)} ${props.unit}`
          : '';
      }
    },
    xAxis: {
      type: props.logarithmic ? 'log' : 'value',
      min: props.logarithmic ? undefined : 0,
      name: `${props.metric} (${props.unit})`,
      nameLocation: 'middle',
      nameGap: 28,
      nameTextStyle: { color: '#748399', fontSize: 11 },
      axisLabel: { color: '#748399', fontSize: 10, formatter: (value: number) => number(value) },
      splitLine: { lineStyle: { color: 'rgba(125, 145, 170, .16)', type: 'dashed' } },
      axisLine: { show: false },
      axisTick: { show: false }
    },
    yAxis: {
      type: 'category',
      inverse: true,
      data: props.rows.map(row => row.id),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        margin: 16,
        width: labelWidth,
        overflow: 'truncate',
        lineHeight: 19,
        formatter: (id: string) => {
          const row = props.rows.find(item => item.id === id);
          return row
            ? `{name|${narrow ? row.parameterSet : row.signature}}\n{detail|#${row.ordinal}  ${row.implementation}}`
            : id;
        },
        rich: {
          name: { color: '#687d9a', fontSize: 12, fontWeight: 600 },
          detail: { color: '#8b98a9', fontSize: 10 }
        }
      }
    },
    series: [
      {
        type: 'bar',
        name: props.metric,
        barWidth: 18,
        showBackground: true,
        backgroundStyle: { color: 'rgba(125, 145, 170, .045)', borderRadius: 3 },
        label: {
          show: true,
          position: 'right',
          color: '#748399',
          fontSize: 11,
          formatter: (value: { value: unknown }) => number(Number(value.value))
        },
        itemStyle: { borderRadius: [0, 3, 3, 0] },
        emphasis: { itemStyle: { opacity: 0.8 } },
        data: props.rows.map(row => ({ value: row.value, itemStyle: { color: row.color } }))
      }
    ]
  };
  instance.setOption(option, true);
  instance.resize();
}

onMounted(() => {
  if (!chartElement.value) return;
  instance = echarts.init(chartElement.value, undefined, { renderer: 'svg' });
  instance.on('click', value => {
    const row = props.rows[value.dataIndex];
    if (row) emit('select', row.id);
  });
  observer = new ResizeObserver(() => render());
  observer.observe(chartElement.value);
  render();
});

watch(
  () => [props.rows, props.metric, props.unit, props.logarithmic, props.locale],
  async () => {
    await nextTick();
    render();
  },
  { deep: true }
);

onBeforeUnmount(() => {
  observer?.disconnect();
  instance?.dispose();
  instance = null;
});
</script>

<template>
  <div class="result-chart-scroll" tabindex="0" :aria-label="description">
    <div
      ref="chartElement"
      class="result-chart"
      :style="{ height: `${height}px` }"
      role="img"
      :aria-label="description"
      data-testid="pqc-experiment-chart"
    />
  </div>
</template>

<style scoped>
.result-chart-scroll {
  max-height: 640px;
  overflow-y: auto;
  overflow-x: hidden;
  scrollbar-width: thin;
  scrollbar-color: #b8c8e2 transparent;
  scrollbar-gutter: stable;
}
.result-chart-scroll::-webkit-scrollbar {
  width: 7px;
}
.result-chart-scroll::-webkit-scrollbar-thumb {
  background: #b8c8e2;
  border-radius: 4px;
}
.result-chart-scroll:focus-visible {
  outline: 2px solid #3159b8;
  outline-offset: 2px;
}
.result-chart {
  width: 100%;
  min-width: 0;
}
</style>
