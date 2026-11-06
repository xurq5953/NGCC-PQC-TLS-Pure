<script setup lang="ts">
defineProps<{ name: string }>();
</script>

<template>
  <svg class="ico" viewBox="0 0 24 24" aria-hidden="true">
    <g v-if="name === 'grid'">
      <rect x="3" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="3" width="7" height="7" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" />
      <rect x="14" y="14" width="7" height="7" rx="1.5" />
    </g>
    <g v-if="name === 'lock'">
      <rect x="5" y="10" width="14" height="11" rx="2" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3" />
    </g>
    <g v-if="name === 'chart'"><path d="M4 3v17h17M8 15V9m5 6V5m5 10v-4" /></g>
    <g v-if="name === 'bank'"><path d="M3 8 12 3l9 5H3Zm0 12h18M5 10v7m5-7v7m4-7v7m5-7v7M3 17h18" /></g>
    <g v-if="name === 'payment'">
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="M3 9h18M7 14h3m5 0h2m-2 3h3" />
    </g>
    <g v-if="name === 'clearing'"><path d="M4 7h14l-3-3M20 17H6l3 3M20 7l-4 4M4 17l4-4" /></g>
    <g v-if="name === 'risk'">
      <path d="m12 3 8 3v5c0 5-5 8-8 10-3-2-8-5-8-10V6l8-3Z" />
      <path d="m7 12 3-3 4 6 3-3" />
    </g>
    <g v-if="name === 'arrow'"><path d="M4 12h16m-6-6 6 6-6 6" /></g>
    <g v-if="name === 'chevron'"><path d="m9 5 7 7-7 7" /></g>
    <g v-if="name === 'check'"><path d="m5 12 4 4L19 6" /></g>
    <g v-if="name === 'file'">
      <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Zm0 0v6h6M8 13h8m-8 4h5" />
    </g>
    <g v-if="name === 'user'">
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21v-2a8 8 0 0 1 16 0v2" />
    </g>
    <g v-if="name === 'flow'">
      <rect x="2" y="8" width="5" height="8" rx="1" />
      <rect x="17" y="8" width="5" height="8" rx="1" />
      <path d="M7 12h10m-4-3 3 3-3 3" />
    </g>
    <g v-if="name === 'info'">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v6m0-10v1" />
    </g>
    <g v-if="name === 'refresh'"><path d="M20 11a8 8 0 0 0-14-5L3 9m0-6v6h6m-5 4a8 8 0 0 0 14 5l3-3m0 6v-6h-6" /></g>
    <g v-if="name === 'save'"><path d="M5 3h12l4 4v14H3V3h2Zm2 0v6h10V3M7 21v-8h10v8" /></g>
    <g v-if="name === 'folder'"><path d="M3 7V4h6l3 3h9v13H3V7Zm0 3h18" /></g>
    <g v-if="name === 'download'"><path d="M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6" /></g>
    <g v-if="name === 'copy'">
      <rect x="8" y="8" width="12" height="13" rx="2" />
      <path d="M16 8V3H3v13h5" />
    </g>
    <g v-if="name === 'x'"><path d="m6 6 12 12M6 18 18 6" /></g>
    <g v-if="name === 'layers'"><path d="m12 3 10 5-10 5L2 8l10-5Zm-9 9 9 5 9-5m-18 5 9 5 9-5" /></g>
    <g v-if="name === 'globe'">
      <circle cx="12" cy="12" r="9" />
      <path d="M3 12h18M12 3c5 5 5 13 0 18-5-5-5-13 0-18Z" />
    </g>
  </svg>
</template>
