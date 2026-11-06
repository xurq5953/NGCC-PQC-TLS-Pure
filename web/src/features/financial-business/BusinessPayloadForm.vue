<script setup lang="ts">
import type { BusinessDraft, Scene } from './payload';
import { scenes } from './payload';
import BusinessIcon from './BusinessIcon.vue';
defineProps<{ scene: Scene; disabled: boolean; size: string; total: string; error: string | null }>();
const draft = defineModel<BusinessDraft>('draft', { required: true });
defineEmits<{ samples: []; regenerate: [] }>();
</script>

<template>
  <section class="panel">
    <header class="panel-heading">
      <div class="panel-title">
        <span class="num">01</span>
        <h2>
          业务报文
          <span class="sub">合成业务数据</span>
        </h2>
      </div>
      <button class="btn btn-quiet" :disabled="disabled" @click="$emit('samples')">
        <BusinessIcon name="folder" />
        已保存样本
      </button>
    </header>
    <div class="panel-body">
      <fieldset :disabled="disabled" class="business-fields">
        <div class="fields">
          <div class="field">
            <label for="task-name">
              样本名称
              <span>最长 64 字</span>
            </label>
            <input id="task-name" v-model="draft.name" maxlength="64" autocomplete="off" />
          </div>
          <div class="field">
            <label for="template">业务模板</label>
            <select id="template" v-model="draft.template">
              <option v-for="t in scenes[scene].templates" :key="t[0]" :value="t[0]">{{ t[1] }}</option>
            </select>
          </div>
          <div class="field">
            <label for="origin">{{ scenes[scene].originLabel }}</label>
            <div class="text-input-icon">
              <BusinessIcon name="bank" />
              <input id="origin" v-model="draft.origin" maxlength="24" autocomplete="off" />
            </div>
          </div>
          <div class="field">
            <label for="channel">{{ scenes[scene].channelLabel }}</label>
            <select id="channel" v-model="draft.channel">
              <option v-for="c in scenes[scene].channels" :key="c">{{ c }}</option>
            </select>
          </div>
        </div>
        <div class="thin-rule"></div>
        <div class="payload-layout">
          <div class="field">
            <label for="granularity">报文内容粒度</label>
            <select id="granularity" v-model.number="draft.granularity">
              <option v-for="n in scenes[scene].granularities" :key="n" :value="n">
                每条报文 · {{ n }} {{ scenes[scene].unit }}
              </option>
            </select>
            <div class="hint">{{ scenes[scene].hint }}</div>
          </div>
          <div class="field">
            <label for="payload-size">
              单条业务报文大小
              <span>UTF-8</span>
            </label>
            <select id="payload-size" v-model.number="draft.bytes">
              <option :value="0">自然编码长度</option>
              <option :value="512">512 B · 紧凑</option>
              <option :value="1024">1,024 B · 标准</option>
              <option :value="2048">2,048 B · 扩展</option>
              <option :value="3072">3,072 B · 上限</option>
            </select>
            <div class="hint">固定大小使用显式测试扩展字段补齐。</div>
          </div>
        </div>
      </fieldset>
      <div class="byte-chips">
        <span class="byte-chip">
          独立报文
          <b>100 条</b>
        </span>
        <i></i>
        <span class="byte-chip">
          每条
          <b>{{ size }}</b>
        </span>
        <i></i>
        <span class="byte-chip">
          本组净载荷
          <b>{{ total }}</b>
        </span>
        <button class="btn btn-quiet regenerate" :disabled="disabled" @click="$emit('regenerate')">
          <BusinessIcon name="refresh" />
          换一组样本
        </button>
      </div>
      <div v-if="error" class="payload-error" role="alert">{{ error }}</div>
      <div class="payload-hint">
        <BusinessIcon name="info" />
        <span>报文只表达业务内容，不执行真实付款、清算或风险决策。大小不含 Base64、实验封装及 TLS 开销。</span>
      </div>
    </div>
  </section>
</template>
