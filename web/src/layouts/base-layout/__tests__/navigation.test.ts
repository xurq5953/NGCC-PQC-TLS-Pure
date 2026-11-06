import { afterEach, describe, expect, it, vi } from 'vitest';
import { h, ref } from 'vue';
import { flushPromises, mount, shallowMount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';
import BaseLayout from '../index.vue';
import TlsWorkspaceShell from '@/features/benchmark/TlsWorkspaceShell.vue';
import { workspacePageForRoute } from '@/features/benchmark/workspace-shell';

vi.mock('@sa/materials', () => ({
  AdminLayout: { name: 'AdminLayout', props: ['tabVisible'], template: '<div />' },
  LAYOUT_SCROLL_EL_ID: 'scroll'
}));
vi.mock('@/store/modules/app', () => ({ useAppStore: () => ({}) }));
vi.mock('@/store/modules/theme', () => ({
  useThemeStore: () => ({
    layout: { mode: 'vertical' },
    tab: { visible: true },
    header: {},
    sider: {},
    footer: {}
  })
}));
vi.mock('@/layouts/modules/global-menu/context', () => ({
  provideMixMenuContext: () => ({
    secondLevelMenus: ref([]),
    childLevelMenus: ref([]),
    isActiveFirstLevelMenuHasChildren: ref(false)
  })
}));
vi.mock('@/layouts/modules/global-header/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/global-sider/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/global-tab/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/global-content/index.vue', () => ({
  default: { name: 'GlobalContent', props: ['showPadding'], template: '<RouterView />' }
}));
vi.mock('@/layouts/modules/global-footer/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/theme-drawer/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/global-menu/index.vue', () => ({ default: {} }));

describe('experiment navigation in the application layout', () => {
  afterEach(() => vi.unstubAllEnvs());
  it('renders experiment routes without the administration layout and restores it on other pages', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:pathMatch(.*)*', component: {} }]
    });
    await router.push('/pqc/payment/workbench');
    await router.isReady();
    const wrapper = shallowMount(BaseLayout, {
      global: { plugins: [router], renderStubDefaultSlot: true }
    });
    for (const path of [
      '/pqc/payment/workbench',
      '/pqc/benchmark',
      '/pqc/dashboard/cockpit',
      '/pqc/dashboard/cockpit?view=legacy'
    ]) {
      await router.push(path);
      expect(wrapper.findComponent({ name: 'AdminLayout' }).exists()).toBe(false);
      expect(wrapper.findComponent({ name: 'GlobalContent' }).props('showPadding')).toBe(false);
    }
    await router.push('/home');
    expect(wrapper.findComponent({ name: 'AdminLayout' }).props('tabVisible')).toBe(true);
    wrapper.unmount();
  });

  it('keeps the same sidebar and header DOM while only route content changes', async () => {
    const entries = [
      ['/pqc/payment/workbench', 'business', '业务设置'],
      ['/pqc/benchmark', 'tls', 'TLS 设置'],
      ['/pqc/dashboard/cockpit', 'results', '实验结果']
    ] as const;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: entries.map(([path, page]) => ({
        path,
        component: {
          setup: () => () =>
            h(
              TlsWorkspaceShell,
              { page, compact: page === 'tls' },
              { default: () => h('div', { class: 'route-content' }, page) }
            )
        }
      }))
    });
    await router.push(entries[0][0]);
    await router.isReady();
    const wrapper = mount(BaseLayout, {
      global: { plugins: [router], stubs: { TlsIcon: true, TlsIconSprite: true } }
    });
    const sidebar = wrapper.get('.sidebar').element;
    const header = wrapper.get('.topbar').element;
    for (const [path, page, title] of [...entries, entries[0], entries[1]]) {
      await router.push(path);
      await flushPromises();
      expect(wrapper.findAll('.sidebar')).toHaveLength(1);
      expect(wrapper.get('.sidebar').element).toBe(sidebar);
      expect(wrapper.get('.topbar').element).toBe(header);
      expect(wrapper.get('.breadcrumb .current').text()).toBe(title);
      expect(wrapper.get('.sidebar .nav-item[aria-current="page"]').text()).toBe(title);
      expect(wrapper.get('.route-content').text()).toBe(page);
      expect(wrapper.find('.workspace-page.compact-layout').exists()).toBe(page === 'tls');
    }
    wrapper.unmount();
  });

  it('preserves the generic business step when payment is disabled', () => {
    vi.stubEnv('VITE_PQC_PAYMENT_ENABLED', 'false');
    expect(workspacePageForRoute({ path: '/pqc/benchmark', query: {} })).toBe('business');
    expect(workspacePageForRoute({ path: '/pqc/benchmark', query: { step: 'tls' } })).toBe('tls');
    expect(workspacePageForRoute({ path: '/home', query: {} })).toBeNull();
  });

  it.each([
    ['business', '业务设置'],
    ['tls', 'TLS 设置'],
    ['results', '实验结果']
  ] as const)('uses the shared navigation and breadcrumb for %s', async (page, title) => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:pathMatch(.*)*', component: {} }]
    });
    await router.push('/home');
    await router.isReady();
    const wrapper = mount(TlsWorkspaceShell, {
      props: { page },
      global: {
        plugins: [router],
        stubs: { TlsIcon: true, TlsIconSprite: true }
      }
    });
    expect(wrapper.get('.sidebar .nav-item[aria-current="page"]').text()).toBe(title);
    expect(wrapper.get('.breadcrumb .current').text()).toBe(title);
    expect(wrapper.findAll('.sidebar .nav-item')).toHaveLength(3);
    wrapper.unmount();
  });
});
