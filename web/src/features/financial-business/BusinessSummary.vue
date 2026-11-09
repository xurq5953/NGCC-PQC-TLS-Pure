<script setup lang="ts">
import type { Scene } from './payload';
import { byteFormat, fixedWorkloads, scenes } from './payload';
import BusinessIcon from './BusinessIcon.vue';
defineProps<{
  scene: Scene | null;
  template: string;
  granularity: string;
  size: string;
  networkCount: number;
  rounds: number;
  total: number;
  disabled: boolean;
  busy: boolean;
  saved: boolean;
  itemCount: number;
  legacy?: boolean;
}>();
defineEmits<{ next: []; save: [] }>();
</script>

<template>
  <aside class="summary" aria-label="业务配置摘要">
    <section class="summary-box">
      <header class="summary-top">
        <div class="summary-kicker">
          <span>WORKLOAD SUMMARY</span>
          <BusinessIcon name="layers" />
        </div>
        <h2>{{ scene ? scenes[scene].title : '历史 / 通用报文' }}</h2>
        <p>当前业务与通信负载</p>
      </header>
      <div class="summary-body">
        <div class="summary-row">
          <span>报文结构</span>
          <b>{{ template }}</b>
        </div>
        <div class="summary-row">
          <span>内容粒度</span>
          <b>{{ granularity }}</b>
        </div>
        <div class="summary-row">
          <span>单条大小</span>
          <b>{{ size }}</b>
        </div>
        <div class="summary-row">
          <span>网络场景</span>
          <b>{{ networkCount }} 个</b>
        </div>
        <div class="sum-rule"></div>
        <div class="summary-metric">
          <div>
            <label>计划完整业务周期</label>
            <strong>
              {{
                Number.isInteger(rounds) && rounds > 0 && rounds <= 100 ? (rounds * networkCount).toLocaleString() : '—'
              }}
              <small>轮</small>
            </strong>
          </div>
          <div>
            <label>计划发送报文</label>
            <strong>
              {{
                Number.isInteger(rounds) && rounds > 0 && rounds <= 100
                  ? (itemCount * rounds * networkCount).toLocaleString()
                  : '—'
              }}
              <small>条</small>
            </strong>
          </div>
        </div>
        <div v-if="scene && !legacy" class="summary-row">
          <span>每周期固定规模</span>
          <b>
            {{ fixedWorkloads[scene].item_count.toLocaleString() }} 项 ·
            {{ fixedWorkloads[scene].request_count.toLocaleString() }} POST
          </b>
        </div>
        <p v-if="legacy" class="summary-clarify">旧协议历史数据，仅供查看/旧实验；不适用新场景执行策略。</p>
        <div class="summary-clarify">按每个 TLS 算法组合计算，包含已选网络。重复发送量不等于新增业务数量。</div>
        <div class="bytes-total">
          <span>计划业务净载荷</span>
          <strong>
            {{
              Number.isInteger(rounds) && rounds > 0 && rounds <= 100 ? byteFormat(total * rounds * networkCount) : '—'
            }}
          </strong>
        </div>
        <div class="total-caption">仅为配置推算，不是实测通信量。</div>
        <section class="identity">
          <h3 class="identity-title">
            <BusinessIcon name="user" />
            身份关系说明
          </h3>
          <div class="identity-path">
            <div class="identity-node">
              <b>{{ scene ? scenes[scene].from : '原报文业务主体' }}</b>
              <span>业务字段 · 不承担登录鉴权</span>
            </div>
            <div class="identity-node">
              <b>{{ scene ? scenes[scene].to : 'TLS 接收服务' }}</b>
              <span>TLS 服务端证书认证</span>
            </div>
          </div>
          <p class="identity-foot">三个场景沿用相同的服务端认证机制。证书与签名算法在 TLS 设置中独立选择。</p>
        </section>
      </div>
      <div class="summary-actions">
        <button
          class="btn btn-primary"
          data-testid="pqc-business-next"
          :disabled="disabled || busy"
          @click="$emit('next')"
        >
          {{ busy ? '正在准备…' : '前往 TLS 设置' }}
          <BusinessIcon name="arrow" />
        </button>
        <button class="btn" :disabled="disabled || busy || saved" @click="$emit('save')">
          <BusinessIcon name="save" />
          {{ saved ? '已保存 · 原样使用' : '保存业务样本' }}
        </button>
        <p class="next-caption">下一步独立选择密码算法与 TLS 参数</p>
      </div>
    </section>
    <div class="scope-card">
      <div class="scope-title">
        <BusinessIcon name="layers" />
        三层架构 · 职责分离
      </div>
      <p>本页仅准备业务报文与上层通信负载。统一 TLS 中间层与密码算法实现保持独立。</p>
    </div>
  </aside>
</template>
