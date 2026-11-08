<script setup lang="ts">
import { computed } from 'vue';
import type { Group } from '@/service/pqc/benchmark-api';
const props = defineProps<{ progress?: Group['progress']; status: string }>();
const labels: Record<string, string> = {
  submitting: '正在提交实验',
  queued: '等待执行',
  algorithms: '检查 TLS 算法配置',
  tls: '检查 KEM 与 TLS 环境',
  network: '准备网络环境',
  data: '准备测试数据',
  connection: '准备 TLS 连接',
  transport: 'TLS 握手与数据传输',
  running: '执行实验',
  retrying: '本次 TLS 调用失败，正在使用新连接重试',
  completed: '实验完成',
  completed_with_failures: '目标成功次数已完成，失败尝试已单独记录',
  failed: '实验失败',
  cancelled: '实验已取消',
  interrupted: '实验已中断'
};
const finished = computed(() =>
  ['completed', 'completed_with_failures', 'failed', 'cancelled', 'interrupted'].includes(props.status)
);
const percent = computed(() => {
  const value = props.progress?.percent ?? (props.status.startsWith('completed') ? 100 : 0);
  return Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
});
const phase = computed(() => (finished.value ? props.status : (props.progress?.phase ?? props.status)));
</script>

<template>
  <section class="lab-panel mb-4" data-testid="pqc-experiment-progress" aria-label="实验进度">
    <div class="flex items-center justify-between gap-3 mb-3" aria-live="polite">
      <span>{{ labels[phase] ?? '执行实验' }}</span>
      <strong>{{ percent }}%</strong>
    </div>
    <div
      class="progress-track"
      role="progressbar"
      aria-label="实验进度"
      :aria-valuenow="percent"
      :aria-valuemin="0"
      :aria-valuemax="100"
    >
      <div class="progress-fill" :class="{ active: !finished }" :style="{ width: `${percent}%` }" />
    </div>
    <p v-if="progress" class="lab-muted mt-2">
      已成功 {{ progress.completed_repeats }} / {{ progress.total_repeats }} 次调用
      <span v-if="progress.attempted_repeats !== undefined">· 实际尝试 {{ progress.attempted_repeats }} 次</span>
      <span v-if="progress.failed_attempts">· 失败尝试 {{ progress.failed_attempts }} 次</span>
    </p>
  </section>
</template>

<style scoped>
.progress-track {
  width: 100%;
  height: 8px;
  border-radius: 8px;
  overflow: hidden;
  background: #8882;
}
.progress-fill {
  height: 100%;
  background: linear-gradient(90deg, #2563eb, #06b6d4, #8b5cf6, #ec4899);
  background-size: 100% 100%;
  transition: width 300ms ease-out;
}
.progress-fill.active {
  background-size: 200% 100%;
  animation: progress-colors 6s ease-in-out infinite alternate;
}
@keyframes progress-colors {
  to {
    background-position: 100% 0;
  }
}
@media (prefers-reduced-motion: reduce) {
  .progress-fill {
    transition: none;
    animation: none;
    background-size: 100% 100%;
  }
}
</style>
