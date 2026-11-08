import { createApp, h } from 'vue';
import { createPinia } from 'pinia';
import { createRouter, createWebHistory, RouterView } from 'vue-router';
import * as naive from 'naive-ui';
import BusinessRoute from '@/views/pqc/payment/workbench.vue';
import TlsRoute from '@/views/pqc/benchmark/index.vue';
import ResultsRoute from '@/views/pqc/dashboard/cockpit.vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';


import 'virtual:uno.css';

const router = createRouter({ history: createWebHistory(), routes: [
  { path: '/pqc/payment/workbench', component: BusinessRoute },
  { path: '/pqc/benchmark', component: TlsRoute },
  { path: '/pqc/dashboard/cockpit', component: ResultsRoute },
  { path: '/', redirect: '/pqc/payment/workbench' }
] });
const app = createApp({ setup: () => () => h(naive.NConfigProvider, {
  theme: new URLSearchParams(location.search).has('dark') ? naive.darkTheme : null,
  themeOverrides: { common: { primaryColor: '#2455db', primaryColorHover: '#426ee7', primaryColorPressed: '#1944bc' } }
}, { default: () => h(RouterView) }) });

for (const [name, component] of Object.entries(naive)) if (/^N[A-Z]/.test(name)) app.component(name, component);
app.use(createPinia()).use(router);
await router.isReady();
app.mount('#app');
window.__reviewStore = usePqcExperimentStore();
const style = document.createElement('style');
const dark = new URLSearchParams(location.search).has('dark');
document.documentElement.classList.toggle('dark', dark);
style.textContent = `body{margin:0;background:${dark ? '#101014' : '#f3f6fb'};font-family:Arial,"Noto Sans CJK SC",sans-serif}#app{min-height:100vh}*{box-sizing:border-box}.review-brand>a{display:flex;align-items:center;text-decoration:none;color:#2455db;white-space:nowrap}.review-brand h2{margin:0;font-size:16px}`;
document.head.append(style);
