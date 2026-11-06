<script setup lang="ts">
import { computed, inject, provide } from 'vue';
import { NConfigProvider } from 'naive-ui';
import TlsIcon from './TlsIcon.vue';
import TlsIconSprite from './TlsIconSprite.vue';
import { workspaceShellKey } from './workspace-shell';
import './tls-settings.css';
const nested = inject(workspaceShellKey, false);
provide(workspaceShellKey, true);
const props = withDefaults(defineProps<{ compact?: boolean; page?: 'business' | 'tls' | 'results' }>(), {
  compact: false,
  page: 'tls'
});
const title = computed(() => ({ business: '业务设置', tls: 'TLS 设置', results: '实验结果' })[props.page]);
const business =
  import.meta.env.VITE_PQC_PAYMENT_ENABLED === 'false' ? '/pqc/benchmark?step=business' : '/pqc/payment/workbench';
const navigation = [
  { page: 'business', label: '业务设置', icon: 'db', to: business },
  { page: 'tls', label: 'TLS 设置', icon: 'sliders', to: '/pqc/benchmark?step=tls' },
  { page: 'results', label: '实验结果', icon: 'chart', to: '/pqc/dashboard/cockpit' }
];
const themeOverrides = {
  common: {
    primaryColor: '#2859d1',
    primaryColorHover: '#3769df',
    primaryColorPressed: '#1c46b2',
    borderColor: '#e2e8f1',
    textColorBase: '#21304a',
    borderRadius: '7px'
  }
};
</script>

<template>
  <div v-if="nested" class="workspace-page" :class="{ 'compact-layout': compact }">
    <slot />
  </div>
  <NConfigProvider v-else :theme="null" :theme-overrides="themeOverrides">
    <div class="tls-design" :class="{ 'compact-layout': compact }" :data-workspace-page="page">
      <TlsIconSprite />
      <aside class="sidebar" aria-label="应用导航">
        <RouterLink
          :to="business"
          class="brand"
          aria-label="NGCC · PQC 密码实验工作台"
          style="color: inherit; text-decoration: none"
        >
          <div class="brand-mark">
            <svg width="34" height="38" viewBox="0 0 34 38" fill="none" aria-hidden="true">
              <path d="M17 2 31 10v18l-14 8L3 28V10L17 2Z" stroke="currentColor" stroke-width="1.5" />
              <path d="m10 15 7-4 7 4v8l-7 4-7-4v-8Z" stroke="currentColor" stroke-width="1.5" />
              <path d="m17 11 0-9M10 15 3 10m21 5 7-5M17 27v9" stroke="currentColor" stroke-width="1.5" />
            </svg>
          </div>
          <div>
            <div class="brand-name">NGCC · PQC</div>
            <div class="brand-desc">密码实验工作台</div>
          </div>
        </RouterLink>
        <div class="nav-heading">实验工作区</div>
        <RouterLink
          v-for="item in navigation"
          :key="item.page"
          :to="item.to"
          class="nav-item"
          :class="item.page === page ? 'active' : 'inactive'"
          :aria-current="item.page === page ? 'page' : false"
          style="text-decoration: none"
        >
          <TlsIcon :name="item.icon" />
          <span>{{ item.label }}</span>
          <span v-if="item.page === page" class="nav-dot"></span>
        </RouterLink>
        <div class="sidebar-bottom">
          <div class="side-mini">NGCC-PQC-TLS</div>
          <div class="side-version">研究与演示 · 本地实验</div>
          <div class="side-foot">
            <TlsIcon name="code" class="icon-sm" />
            REFERENCE C / TLS 1.3
          </div>
        </div>
      </aside>
      <div class="app">
        <header class="topbar">
          <div class="breadcrumb">
            <span>实验工作区</span>
            <span class="slash">/</span>
            <span class="current">{{ title }}</span>
          </div>
          <div class="mobile-brand">NGCC · PQC</div>
          <div class="prototype-label">
            <span class="marker"></span>
            <span>Reference C · 本地实验</span>
          </div>
        </header>
        <nav class="workspace-mobile-nav" aria-label="实验工作区导航">
          <RouterLink
            v-for="item in navigation"
            :key="item.page"
            :to="item.to"
            :class="{ active: item.page === page }"
            :aria-current="item.page === page ? 'page' : false"
          >
            <TlsIcon :name="item.icon" />
            {{ item.label }}
          </RouterLink>
        </nav>
        <slot />
      </div>
    </div>
  </NConfigProvider>
</template>
