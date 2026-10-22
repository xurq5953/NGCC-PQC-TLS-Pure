<script setup lang="ts">
import { useThemeVars } from 'naive-ui';
import './lab.css';

defineProps<{ title: string; description: string }>();
const theme = useThemeVars();
</script>

<template>
  <main
    class="pqc-lab"
    :style="{
      '--lab-surface': theme.cardColor,
      '--lab-text': theme.textColor1,
      '--lab-muted': theme.textColor3,
      '--lab-border': theme.dividerColor,
      '--lab-primary': theme.primaryColor,
      '--lab-background': theme.bodyColor
    }"
  >
    <header class="lab-header">
      <div class="lab-brand">
        <span class="lab-symbol" aria-hidden="true">
          <span />
          <span />
          <span />
        </span>
        <div>
          <div class="lab-eyebrow">NGCC · PQC / TLS</div>
          <h1>{{ title }}</h1>
        </div>
      </div>
      <p class="lab-description">{{ description }}</p>
      <span class="lab-protocol">TLS 1.3</span>
    </header>
    <nav class="lab-navigation" aria-label="实验导航"><slot name="navigation" /></nav>
    <section class="lab-content"><slot /></section>
  </main>
</template>

<style scoped>
.pqc-lab {
  min-width: 0;
  color: var(--lab-text);
}
.lab-header {
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 24px 28px;
  border: 1px solid var(--lab-border);
  border-bottom: 0;
  border-radius: 12px 12px 0 0;
  background: var(--lab-surface);
}
.lab-brand {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 12px;
}
.lab-symbol {
  display: flex;
  align-items: end;
  gap: 4px;
  width: 35px;
  height: 34px;
}
.lab-symbol span {
  width: 7px;
  border-radius: 3px;
  background: var(--lab-primary);
}
.lab-symbol span:nth-child(1) {
  height: 17px;
  opacity: 0.5;
}
.lab-symbol span:nth-child(2) {
  height: 28px;
}
.lab-symbol span:nth-child(3) {
  height: 22px;
  opacity: 0.75;
}
.lab-eyebrow {
  margin-bottom: 4px;
  color: var(--lab-muted);
  font-size: 10px;
  font-weight: 650;
  letter-spacing: 0.15em;
}
.lab-header h1 {
  margin: 0;
  font-size: 21px;
  font-weight: 650;
  letter-spacing: -0.03em;
}
.lab-description {
  flex: 1;
  margin: 18px 0 0;
  color: var(--lab-muted);
  font-size: 12px;
}
.lab-protocol {
  padding: 5px 9px;
  border: 1px solid var(--lab-border);
  border-radius: 5px;
  font:
    11px ui-monospace,
    monospace;
  white-space: nowrap;
}
.lab-navigation {
  padding: 0 28px;
  border: 1px solid var(--lab-border);
  background: var(--lab-surface);
}
.lab-content {
  padding-top: 24px;
}
@media (max-width: 960px) {
  .lab-description {
    display: none;
  }
  .lab-header {
    justify-content: space-between;
  }
}
@media (max-width: 600px) {
  .lab-header {
    padding: 18px 16px;
  }
  .lab-navigation {
    padding: 0 16px;
  }
  .lab-header h1 {
    font-size: 18px;
  }
  .lab-content {
    padding-top: 16px;
  }
}
</style>
