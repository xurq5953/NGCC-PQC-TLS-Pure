import { describe, expect, it, vi } from 'vitest';
import { ref } from 'vue';
import { shallowMount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';
import BaseLayout from '../index.vue';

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
vi.mock('@/layouts/modules/global-content/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/global-footer/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/theme-drawer/index.vue', () => ({ default: {} }));
vi.mock('@/layouts/modules/global-menu/index.vue', () => ({ default: {} }));

describe('experiment navigation in the application layout', () => {
  it('keeps workspace tabs hidden on experiment pages and restores them on other pages', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:pathMatch(.*)*', component: {} }]
    });
    await router.push('/pqc/payment/workbench');
    await router.isReady();
    const wrapper = shallowMount(BaseLayout, { global: { plugins: [router] } });
    for (const path of [
      '/pqc/payment/workbench',
      '/pqc/benchmark',
      '/pqc/dashboard/cockpit',
      '/pqc/dashboard/cockpit?view=legacy'
    ]) {
      await router.push(path);
      expect(wrapper.findComponent({ name: 'AdminLayout' }).props('tabVisible')).toBe(false);
    }
    await router.push('/home');
    expect(wrapper.findComponent({ name: 'AdminLayout' }).props('tabVisible')).toBe(true);
    wrapper.unmount();
  });
});
