<script setup lang="ts">
import type { Scene } from './payload';
import { scenes } from './payload';
import BusinessIcon from './BusinessIcon.vue';
defineProps<{ scene: Scene | null; disabled: boolean }>();
defineEmits<{ select: [scene: Scene] }>();
</script>

<template>
  <section class="scenes" aria-label="金融场景选择">
    <button
      v-for="(c, id) in scenes"
      :key="id"
      type="button"
      class="scene"
      :class="{ selected: scene === id }"
      :aria-pressed="scene === id"
      :disabled="disabled"
      :data-scene="id"
      @click="$emit('select', id)"
    >
      <div class="scene-top">
        <span class="scene-icon"><BusinessIcon :name="id" /></span>
        <span class="scene-index">{{ c.index }}</span>
      </div>
      <h2>{{ c.title }}</h2>
      <p>{{ c.subtitle }}</p>
      <span class="scene-label">{{ c.badge }}</span>
      <BusinessIcon name="check" class="scene-check" />
    </button>
  </section>
  <section class="profile-strip" aria-label="场景通信说明">
    <div class="profile-cell">
      <div class="tag">
        <BusinessIcon name="flow" />
        主要通信模式
      </div>
      <p>{{ scene ? scenes[scene].mode : '现有请求传输 → TLS 接收服务' }}</p>
    </div>
    <div class="profile-cell">
      <div class="tag">
        <BusinessIcon name="file" />
        报文特点
      </div>
      <p>{{ scene ? scenes[scene].payload : '保留原始载荷 · 不推断业务结构' }}</p>
    </div>
    <div class="profile-cell">
      <div class="tag">
        <BusinessIcon name="user" />
        身份关系
      </div>
      <p>{{ scene ? scenes[scene].identity : '原报文字段 → TLS 接收服务' }}</p>
    </div>
  </section>
</template>
