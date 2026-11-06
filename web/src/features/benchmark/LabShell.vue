<script setup lang="ts">
import './lab.css';
</script>

<template>
  <main
    class="pqc-lab"
    :style="{
      '--lab-surface': 'var(--surface, #fff)',
      '--lab-text': 'var(--text, #21304a)',
      '--lab-muted': 'var(--muted, #66758b)',
      '--lab-border': 'var(--border, #e2e8f1)',
      '--lab-primary': 'var(--blue, #2859d1)',
      '--lab-background': 'var(--bg, #f3f5f9)'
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
