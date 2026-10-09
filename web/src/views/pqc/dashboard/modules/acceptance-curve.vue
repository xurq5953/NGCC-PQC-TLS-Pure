<script setup lang="ts">
import { watch } from 'vue';
import type { ReasonCode, RunResult } from '@/service/pqc/generated/contracts';
import { useEcharts } from '@/hooks/common/echarts';

defineOptions({ name: 'PqcAcceptanceCurve' });

interface Props {
  hasRun: boolean;
  active: boolean;
  points: RunResult['acceptance_curve'];
  throughput: number | null;
  throughputReason: ReasonCode | null;
}

const props = defineProps<Props>();

const { domRef, updateOptions } = useEcharts(
  () => ({
    animation: false,
    tooltip: {
      trigger: 'axis',
      valueFormatter: value => `${Number(value).toLocaleString()} 指令`
    },
    grid: { left: 48, right: 18, top: 18, bottom: 34 },
    xAxis: {
      type: 'value' as const,
      name: '耗时 (ms)',
      nameLocation: 'middle' as const,
      nameGap: 24,
      axisLabel: { formatter: (value: number) => value.toLocaleString() }
    },
    yAxis: {
      type: 'value' as const,
      name: '唯一受理数',
      min: 0,
      minInterval: 1,
      axisLabel: { formatter: (value: number) => value.toLocaleString() }
    },
    series: [
      {
        name: '唯一受理数',
        type: 'line' as const,
        smooth: false,
        showSymbol: props.points.length < 2,
        symbolSize: 7,
        connectNulls: false,
        lineStyle: { width: 2, color: '#3b82f6' },
        itemStyle: { color: '#3b82f6' },
        areaStyle: { opacity: 0.1, color: '#3b82f6' },
        data: [] as Array<[number, number]>
      }
    ]
  }),
  {
    onRender(instance) {
      instance.hideLoading();
    }
  }
);

watch(
  () => props.points,
  points => {
    updateOptions(options => {
      options.series[0].showSymbol = points.length < 2;
      options.series[0].data = points.map(point => [point.elapsed_ms, point.unique_accepted] as [number, number]);
      return options;
    });
  },
  { immediate: true, deep: true }
);

function formatThroughput(value: number | null): string {
  return value === null ? '未采集' : `${value.toLocaleString()} 条/秒`;
}
</script>

<template>
  <NCard data-testid="pqc-acceptance-curve" :bordered="false" size="small" class="card-wrapper curve-card">
    <div class="curve-heading">
      <div>
        <h2>真实受理曲线</h2>
        <p>只绘制 RunResult 或已确认事件派生的时间与唯一受理观察</p>
      </div>
      <div
        data-testid="pqc-metric-throughput"
        class="throughput"
        :title="hasRun && throughput === null ? (throughputReason ?? '原因未提供') : undefined"
      >
        <span>受理吞吐</span>
        <strong>{{ hasRun ? formatThroughput(throughput) : '等待 Run 数据' }}</strong>
        <small v-if="hasRun && throughput === null">{{ throughputReason ?? '最终 RunResult 尚未提交' }}</small>
      </div>
    </div>
    <div class="chart-frame">
      <div
        ref="domRef"
        data-testid="pqc-acceptance-curve-chart"
        class="curve-chart"
        :aria-hidden="points.length === 0"
      />
      <div v-if="points.length === 0" class="chart-empty">
        <NEmpty
          :description="
            !hasRun ? '等待 Run 曲线数据' : active ? '等待带有效 elapsed_ms 的受理事件' : '本轮没有满足条件的曲线观测'
          "
          size="small"
        />
      </div>
    </div>
    <div class="curve-footnote">空数据不会补点、插值、动画计数或填成 0。</div>
  </NCard>
</template>

<style scoped>
.curve-card {
  min-width: 0;
  min-height: 290px;
}
.curve-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.curve-heading > div:first-child {
  min-width: 0;
}
h2,
p {
  margin: 0;
}
h2 {
  font-size: 14px;
  font-weight: 650;
}
.curve-heading p,
.curve-footnote,
.throughput span,
.throughput small {
  color: var(--text-color-3);
  font-size: 10px;
}
.curve-heading p {
  margin-top: 3px;
}
.throughput {
  display: flex;
  min-width: 0;
  max-width: 45%;
  flex: 0 1 auto;
  flex-direction: column;
  align-items: flex-end;
  text-align: right;
}
.throughput strong {
  font-size: 15px;
  font-variant-numeric: tabular-nums;
}
.throughput strong,
.throughput small {
  overflow-wrap: anywhere;
}
.chart-frame {
  position: relative;
  height: 210px;
  margin-top: 3px;
}
.curve-chart {
  width: 100%;
  height: 100%;
}
.chart-empty {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  pointer-events: none;
}
.curve-footnote {
  padding-top: 3px;
  border-top: 1px solid var(--divider-color);
}
</style>
