import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { defineComponent, h } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { flushPromises, mount } from '@vue/test-utils';
import type { History } from '@/service/pqc/benchmark-api';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import BenchmarkPage from '../BenchmarkPage.vue';
import BusinessPage from '../BusinessPage.vue';
import SettingsPage from '../SettingsPage.vue';
import BenchmarkRoute from '@/views/pqc/benchmark/index.vue';
import Cockpit from '@/views/pqc/dashboard/cockpit.vue';

vi.mock('@/service/pqc/benchmark-api', () => ({ preview: vi.fn() }));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));
const business = '/pqc/payment/workbench';
const tls = '/pqc/benchmark';
const results = '/pqc/dashboard/cockpit';
const ID = '11111111-1111-4111-8111-111111111111';

async function render(path: string, entries: History[] = []) {
  const store = usePqcExperimentStore();
  store.activateReadOnly();
  vi.spyOn(store, 'initializeSettings').mockImplementation(async () => {
    store.activateReadOnly();
  });
  const history = vi.spyOn(store, 'loadHistory').mockImplementation(async () => {
    store.history = entries;
    store.historyTotal = entries.length;
  });
  const open = vi.spyOn(store, 'openGroup').mockResolvedValue();
  const start = vi.spyOn(store, 'start');
  const routes = (
    [
      ['business', business],
      ['tls', tls],
      ['results', results]
    ] as const
  ).map(([page, routePath]) => ({
    path: routePath,
    component:
      page === 'tls'
        ? BenchmarkRoute
        : page === 'results'
          ? Cockpit
          : defineComponent({ setup: () => () => h(BenchmarkPage, { page }) })
  }));
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push(path);
  await router.isReady();
  const wrapper = mount(
    { template: '<RouterView />' },
    {
      global: {
        plugins: [router],
        stubs: {
          BusinessPage: true,
          SettingsPage: true,
          BenchmarkResults: true,
          NCard: { template: '<div><slot /><slot name="header-extra" /></div>' },
          NSpace: { template: '<div><slot /></div>' },
          NButton: { template: '<button><slot /></button>' },
          NSteps: true,
          NStep: true,
          NAlert: true,
          NSpin: true,
          NTag: true,
          NTable: true,
          NEmpty: true,
          NPagination: true
        }
      }
    }
  );
  await flushPromises();
  return { store, router, wrapper, history, open, start };
}

describe('three independent experiment routes', () => {
  afterEach(() => vi.unstubAllEnvs());
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it('moves between distinct pages, preserves settings on back, and opens submitted results', async () => {
    const { store, router, wrapper, open, start } = await render(business);
    expect(wrapper.find('.lab-navigation, .lab-tabs, .lab-header').exists()).toBe(false);
    expect(wrapper.findComponent(BusinessPage).exists()).toBe(true);
    store.repetitions = 20;
    wrapper.findComponent(BusinessPage).vm.$emit('confirmed');
    await flushPromises();
    expect(router.currentRoute.value.path).toBe(tls);
    expect(wrapper.findComponent(BusinessPage).exists()).toBe(false);
    expect(wrapper.findComponent(SettingsPage).exists()).toBe(true);
    wrapper.findComponent(SettingsPage).vm.$emit('back');
    await flushPromises();
    expect(router.currentRoute.value.path).toBe(business);
    expect(store.repetitions).toBe(20);
    store.repetitions = 10;
    expect(store.businessConfirmed).toBe(false);
    wrapper.findComponent(BusinessPage).vm.$emit('confirmed');
    await flushPromises();
    wrapper.findComponent(SettingsPage).vm.$emit('submitted', ID);
    await flushPromises();
    expect(router.currentRoute.value.path).toBe(results);
    expect(router.currentRoute.value.query.group_id).toBe(ID);
    expect(open).toHaveBeenCalledExactlyOnceWith(ID);
    expect(wrapper.findComponent(SettingsPage).exists()).toBe(false);
    expect(start).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('opens empty results with history collapsed without starting an experiment or loading settings', async () => {
    const { store, wrapper, history, open, start } = await render(results);
    expect(history).toHaveBeenCalledExactlyOnceWith(1);
    expect(open).not.toHaveBeenCalled();
    expect(wrapper.get('n-empty-stub').attributes('description')).toBe('暂无实验记录，点击新建实验开始');
    const historyPanel = wrapper.get('#pqc-experiment-history');
    const historyButton = wrapper.get('button[aria-controls="pqc-experiment-history"]');
    expect(historyPanel.isVisible()).toBe(false);
    await historyButton.trigger('click');
    expect(historyPanel.isVisible()).toBe(true);
    await historyButton.trigger('click');
    expect(historyPanel.isVisible()).toBe(false);
    expect(store.initializeSettings).not.toHaveBeenCalled();
    expect(wrapper.findComponent(BusinessPage).exists()).toBe(false);
    expect(wrapper.findComponent(SettingsPage).exists()).toBe(false);
    expect(start).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it.each([results, `${results}?view=legacy`, `${results}?run_id=${ID}`])(
    'opens the newest experiment from %s and keeps explicitly selected groups',
    async path => {
      const latest = {
        group_id: ID,
        status: 'completed',
        created_at: '2026-11-05T02:00:00Z',
        case_count: 1,
        planned_repeats: 1
      };
      const earlier = {
        ...latest,
        group_id: '22222222-2222-4222-8222-222222222222',
        created_at: '2026-11-04T02:00:00Z'
      };
      const { router, wrapper, open, history } = await render(path, [latest, earlier]);
      expect(history).toHaveBeenCalledExactlyOnceWith(1);
      expect(router.currentRoute.value.query).toEqual({ group_id: ID });
      expect(open).toHaveBeenCalledExactlyOnceWith(ID);
      expect(wrapper.get('[data-testid="pqc-results-explorer"]').find('n-empty-stub, a').exists()).toBe(false);
      await router.push({ path: results, query: { group_id: earlier.group_id } });
      await flushPromises();
      expect(router.currentRoute.value.query.group_id).toBe(earlier.group_id);
      expect(open).toHaveBeenLastCalledWith(earlier.group_id);
      wrapper.unmount();
    }
  );

  it('opens TLS settings directly without requiring business confirmation', async () => {
    const { wrapper } = await render(tls);
    expect(wrapper.findComponent(SettingsPage).exists()).toBe(true);
    expect(wrapper.findComponent(BusinessPage).exists()).toBe(false);
    expect(wrapper.text()).not.toContain('请先确认');
    wrapper.unmount();
  });

  it('keeps a group read error visible when the history sidebar also loads', async () => {
    const { store, router, wrapper, history, open } = await render(results);
    history.mockImplementation(async () => {
      store.groupError = null;
    });
    open.mockImplementation(async () => {
      store.groupError = '无法读取实验组';
    });
    await router.push({ path: results, query: { group_id: ID } });
    await flushPromises();
    expect(store.groupError).toBe('无法读取实验组');
    expect(open).toHaveBeenCalledExactlyOnceWith(ID);
    wrapper.unmount();
  });

  it('redirects previous result bookmarks to the cockpit', async () => {
    const { router, wrapper, open } = await render(`${tls}?group_id=${ID}`);
    expect(router.currentRoute.value.path).toBe(results);
    expect(open).toHaveBeenCalledExactlyOnceWith(ID);
    wrapper.unmount();
  });
  it('keeps generic data, TLS and results usable with payment disabled', async () => {
    vi.stubEnv('VITE_PQC_PAYMENT_ENABLED', 'false');
    const { wrapper, router, open, start } = await render(tls);
    expect(wrapper.findComponent(BusinessPage).exists()).toBe(true);
    wrapper.findComponent(BusinessPage).vm.$emit('confirmed');
    await flushPromises();
    expect(router.currentRoute.value.fullPath).toBe(`${tls}?step=tls`);
    expect(wrapper.findComponent(SettingsPage).exists()).toBe(true);
    wrapper.findComponent(SettingsPage).vm.$emit('submitted', ID);
    await flushPromises();
    expect(router.currentRoute.value.path).toBe(results);
    expect(open).toHaveBeenCalledWith(ID);
    expect(start).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
