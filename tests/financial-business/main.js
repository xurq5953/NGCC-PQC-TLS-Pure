import { computed, createApp, h } from 'vue';
import { createPinia } from 'pinia';
import { createRouter, createWebHistory, RouterView } from 'vue-router';
import * as naive from 'naive-ui';
import BusinessRoute from '@/views/pqc/payment/workbench.vue';
import TlsRoute from '@/views/pqc/benchmark/index.vue';
import ResultsRoute from '@/views/pqc/dashboard/cockpit.vue';
import TlsWorkspaceShell from '@/features/benchmark/TlsWorkspaceShell.vue';
import { workspacePageForRoute } from '@/features/benchmark/workspace-shell';
import GenericBusinessPage from '@/features/benchmark/BusinessPage.vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import 'virtual:uno.css';
import { createDataset } from '@/service/pqc/benchmark-api';
window.__financialCreateDataset = createDataset;
const router = createRouter({ history: createWebHistory(), routes: [
  { path: '/pqc/payment/workbench', component: BusinessRoute },
  { path: '/pqc/benchmark', component: TlsRoute },
  { path: '/pqc/dashboard/cockpit', component: ResultsRoute },
  { path: '/generic-business', component: GenericBusinessPage }
] });
const app = createApp({ setup: () => {
  const page = computed(() => workspacePageForRoute(router.currentRoute.value));
  return () => h(naive.NConfigProvider, {}, { default: () => page.value
    ? h(TlsWorkspaceShell, { page: page.value }, { default: () => h(RouterView) })
    : h(RouterView) });
} });
for (const [name, component] of Object.entries(naive)) if (/^N[A-Z]/.test(name)) app.component(name, component);
app.use(createPinia()).use(router);
window.__financialRouter = router; window.__financialStore = usePqcExperimentStore();
await router.isReady(); app.mount('#app');
const style = document.createElement('style');
style.textContent = 'body{margin:0}*{box-sizing:border-box}';
document.head.append(style);
