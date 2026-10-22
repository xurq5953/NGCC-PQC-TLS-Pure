import { createApp, h } from 'vue';
import { createPinia } from 'pinia';
import { createRouter, createWebHistory, RouterView } from 'vue-router';
import * as naive from 'naive-ui';
import BusinessRoute from '@/views/pqc/payment/workbench.vue';
import TlsRoute from '@/views/pqc/benchmark/index.vue';
import ResultsRoute from '@/views/pqc/dashboard/cockpit.vue';
import GlobalLogo from '@/layouts/modules/global-logo/index.vue';
import SystemLogo from '@/components/common/system-logo.vue';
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
}, { default: () => [h('div', { class: 'review-brand', style: 'width:250px;margin-bottom:24px;--primary-color:36 85 219' }, [h(GlobalLogo)]), h('p', { style: 'font-size:11px;color:#718096;margin-bottom:18px' }, '品牌与页面组件验证 · 合成示例数据，不代表真实实验测量'), h(RouterView)] }) });
app.component('SystemLogo', SystemLogo);
for (const [name, component] of Object.entries(naive)) if (/^N[A-Z]/.test(name)) app.component(name, component);
app.use(createPinia()).use(router);
await router.isReady();
app.mount('#app');
const style = document.createElement('style');
const dark = new URLSearchParams(location.search).has('dark');
document.documentElement.classList.toggle('dark', dark);
style.textContent = `body{margin:0;background:${dark ? '#101014' : '#f3f6fb'};font-family:Arial,"Noto Sans CJK SC",sans-serif}#app{padding:28px 36px;max-width:1440px;margin:auto}*{box-sizing:border-box}.review-brand>a{display:flex;align-items:center;text-decoration:none;color:#2455db;white-space:nowrap}.review-brand h2{margin:0;font-size:16px}@media(max-width:600px){#app{padding:16px 12px}}`;
document.head.append(style);
