<script setup lang="ts">
import { computed, watch } from 'vue';
import { useEcharts } from '@/hooks/common/echarts';
import type { ECOption } from '@/hooks/common/echarts';
import type { Case } from '@/service/pqc/benchmark-api';
import { stageLabel, stageValue } from '@/service/pqc/stage-analysis';
import type { StageMetric } from '@/service/pqc/stage-analysis';
const props = defineProps<{
  rows: Case[];
  metrics: StageMetric[];
  percentile: 'p50' | 'p95';
  cpu?: boolean;
  title: string;
  subtitle: string;
}>();
const values = computed(() =>
  props.rows.flatMap(row => props.metrics.map(metric => stageValue(row, metric.key, props.percentile)))
);
const available = computed(() => values.value.some(value => value !== null));
const unit = computed(() => (props.cpu && Math.max(0, ...values.value.map(value => value ?? 0)) < 1e6 ? 'µs' : 'ms'));
const divisor = computed(() => (props.cpu ? (unit.value === 'µs' ? 1e3 : 1e6) : 1));
const escape = (text: string) =>
  text.replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]!);
function options(): ECOption {
  return {
    animation: false,
    grid: { left: 52, right: 14, top: 28, bottom: 32 },
    xAxis: {
      type: 'category',
      data: props.rows.map((_, index) => String(index + 1).padStart(2, '0')),
      axisLabel: { rotate: 0, interval: 0 }
    },
    yAxis: { type: 'value', min: 0, name: unit.value, splitLine: { lineStyle: { color: '#e9edf3' } } },
    tooltip: {
      trigger: 'axis',
      confine: true,
      extraCssText:
        'max-width: min(340px, calc(100% - 16px)); box-sizing: border-box; white-space: normal; line-height: 1.6;',
      axisPointer: { type: 'shadow' },
      formatter: params => {
        const points = Array.isArray(params) ? params : [params];
        const row = props.rows[points[0]?.dataIndex ?? -1];
        if (!row) return '';
        const percentile = props.percentile === 'p50' ? '50%' : '95%';
        const smallSample = props.metrics.some(
          metric =>
            stageValue(row, metric.key, props.percentile) !== null && row.summary.metrics[metric.key]?.small_sample
        );
        return [
          `<div style="font-weight:600;margin-bottom:4px">${escape(stageLabel(row))}</div>`,
          `<div style="margin-bottom:6px">${props.percentile.toUpperCase()}：至少 ${percentile} 的有效采样耗时不超过对应数值。</div>`,
          ...props.metrics.map(metric => {
            const raw = stageValue(row, metric.key, props.percentile);
            const stats = row.summary.metrics[metric.key];
            const value =
              raw === null
                ? '未采集'
                : `${(raw / divisor.value).toLocaleString('zh-CN', { maximumFractionDigits: 3 })} ${unit.value === 'µs' ? '微秒' : '毫秒'}`;
            const count = raw === null ? '暂无有效采样' : `有效采样：${stats?.count ?? 0} 次`;
            return `<div style="margin-bottom:6px">${escape(metric.label)}：<strong>${escape(value)}</strong><br />${escape(count)}</div>`;
          }),
          `<div>${props.cpu ? '计时范围：算法计算及接口调用的 CPU 耗时。' : '计时范围：包含等待在内的实际经过时间。'}</div>`,
          ...(smallSample
            ? [
                '<div style="margin-top:4px">采样提示：部分指标不足 20 次有效采样，结果可能波动，可增加实验重复次数。</div>'
              ]
            : [])
        ].join('');
      }
    },
    series: props.metrics.map(metric => ({
      name: metric.label,
      type: 'bar',
      barMaxWidth: 16,
      barGap: '15%',
      itemStyle: { color: metric.color, borderRadius: [2, 2, 0, 0] },
      data: props.rows.map(row => {
        const value = stageValue(row, metric.key, props.percentile);
        return value === null ? '-' : value / divisor.value;
      })
    }))
  };
}
const { domRef, updateOptions } = useEcharts(options);
watch(
  () => [props.rows, props.metrics, props.percentile],
  () => void updateOptions(options),
  { deep: true }
);
</script>

<template>
  <section class="stage-chart-card" :aria-label="title">
    <div class="card-heading">
      <h4>{{ title }}</h4>
      <span>独立纵轴 · {{ unit }}</span>
    </div>
    <p>{{ subtitle }}</p>
    <div class="stage-legend">
      <span v-for="metric in metrics" :key="metric.key">
        <i :style="{ background: metric.color }" />
        {{ metric.label }}
      </span>
    </div>
    <div class="plot-wrap">
      <div ref="domRef" class="stage-column-chart" role="img" :aria-label="`${title}竖向分组柱状图`" />
      <p v-if="!available" class="empty-chart">
        {{ cpu ? '未采集 · 历史数据或当前后端无可信 CPU 计时' : '暂无有效成功样本' }}
      </p>
    </div>
  </section>
</template>

<style scoped>
.stage-chart-card {
  min-width: 0;
  padding: 16px;
  border: 1px solid var(--lab-border);
  border-radius: 9px;
}
.card-heading {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
h4 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
p,
.card-heading > span {
  color: var(--lab-muted);
  font-size: 12px;
  margin: 5px 0 10px;
}
.stage-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 12px;
}
.stage-legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.stage-legend i {
  width: 9px;
  height: 9px;
  border-radius: 2px;
}
.plot-wrap {
  position: relative;
}
.stage-column-chart {
  width: 100%;
  min-width: 0;
  height: 270px;
}
.empty-chart {
  position: absolute;
  inset: 40% 16px auto 52px;
  text-align: center;
  padding: 8px;
  background: var(--lab-surface);
  pointer-events: none;
}
@media (max-width: 450px) {
  .stage-chart-card {
    padding: 12px 8px;
  }
}
</style>
