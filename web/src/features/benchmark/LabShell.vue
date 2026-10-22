<script setup lang="ts">
import { useThemeVars } from 'naive-ui';
import './lab.css';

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
    <slot />
  </main>
</template>

<style scoped>
.pqc-lab {
  min-width: 0;
  color: var(--lab-text);
}
</style>
