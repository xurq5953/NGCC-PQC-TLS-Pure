import { afterEach, describe, expect, it, vi } from 'vitest';
import { createMemoryHistory, createRouter } from 'vue-router';
import { flushPromises, mount } from '@vue/test-utils';
import Cockpit from '@/views/pqc/dashboard/cockpit.vue';

// Route selection is the subject of this test. Do not start async production
// module loading after a stubbed route has unmounted.
vi.mock('@/features/legacy/Workbench.vue', () => ({ default: { name: 'LegacyHistory', template: '<div />' } }));
vi.mock('@/features/legacy/Cockpit.vue', () => ({ default: { name: 'LegacyCockpit', template: '<div />' } }));
vi.mock('@/features/benchmark/BenchmarkPage.vue', () => ({ default: { name: 'BenchmarkPage', template: '<div />' } }));

const path = '/pqc/dashboard/cockpit';
const run = '11111111-1111-4111-8111-111111111111';

async function render(query: Record<string, string>) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path, component: Cockpit }] });
  await router.push({ path, query });
  await router.isReady();
  const wrapper = mount(Cockpit, {
    global: {
      plugins: [router],
      stubs: { BenchmarkPage: true, LegacyHistory: true, LegacyCockpit: true, NAlert: true }
    }
  });
  await flushPromises();
  return { wrapper, router };
}

describe('merged legacy UI navigation', () => {
  afterEach(() => vi.unstubAllEnvs());

  it.each(['settings', 'results', 'details'])('keeps the legacy UI mounted when selecting %s', async view => {
    vi.stubEnv('VITE_PQC_LEGACY_HISTORY_ENABLED', 'true');
    const { wrapper, router } = await render({ view: 'legacy' });
    await router.push({ path, query: { view } });
    await flushPromises();
    expect(wrapper.find('legacy-history-stub').exists()).toBe(true);
    expect(wrapper.find('benchmark-page-stub').exists()).toBe(false);
    wrapper.unmount();
  });

  it('opens redesigned run details while retaining old cockpit bookmarks', async () => {
    vi.stubEnv('VITE_PQC_LEGACY_HISTORY_ENABLED', 'true');
    const { wrapper, router } = await render({ run_id: run });
    expect(wrapper.find('legacy-cockpit-stub').exists()).toBe(true);
    await router.push({ path, query: { run_id: run, view: 'details' } });
    await flushPromises();
    expect(wrapper.find('legacy-history-stub').exists()).toBe(true);
    expect(wrapper.find('legacy-cockpit-stub').exists()).toBe(false);
    wrapper.unmount();
  });

  it('honors the local legacy feature switch for remote UI links', async () => {
    vi.stubEnv('VITE_PQC_LEGACY_HISTORY_ENABLED', 'false');
    const { wrapper } = await render({ run_id: run, view: 'details' });
    expect(wrapper.find('benchmark-page-stub').exists()).toBe(true);
    expect(wrapper.find('legacy-history-stub').exists()).toBe(false);
    expect(wrapper.find('legacy-cockpit-stub').exists()).toBe(false);
    wrapper.unmount();
  });
  it('restores legacy dataset detail bookmarks', async () => {
    const { wrapper } = await render({ dataset_id: run });
    expect(wrapper.find('legacy-history-stub').exists()).toBe(true);
    expect(wrapper.find('benchmark-page-stub').exists()).toBe(false);
    wrapper.unmount();
  });
});
