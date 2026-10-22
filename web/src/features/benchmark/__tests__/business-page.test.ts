import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount } from '@vue/test-utils';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import BusinessPage from '../BusinessPage.vue';

vi.mock('@/service/pqc/benchmark-api', () => ({ preview: vi.fn() }));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));

function render(prepareDataset = vi.fn<() => Promise<boolean>>().mockResolvedValue(true)) {
  const wrapper = mount(BusinessPage, {
    props: { prepareDataset },
    global: {
      stubs: {
        DatasetDrawer: true,
        NCard: { template: '<div><slot /></div>' },
        NFormItem: { template: '<div><slot /></div>' },
        NSpace: { template: '<div><slot /></div>' },
        NAlert: { template: '<div><slot /></div>' },
        NInputNumber: true,
        NRadioGroup: { template: '<div><slot /></div>' },
        NRadioButton: true,
        NButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' }
      }
    }
  });
  return { wrapper, prepareDataset, next: () => wrapper.get('[data-testid="pqc-simulate"]').trigger('click') };
}

describe('business confirmation', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    usePqcExperimentStore().activateReadOnly();
  });

  it('shows simulation on first render, generates on demand and locks duplicate clicks', async () => {
    let resolve!: (value: boolean) => void;
    const prepare = vi.fn(
      () =>
        new Promise<boolean>(done => {
          resolve = done;
        })
    );
    const { wrapper, next } = render(prepare);
    await next();
    await next();
    expect(prepare).toHaveBeenCalledTimes(1);
    expect(wrapper.emitted('confirmed')).toBeUndefined();
    resolve(true);
    await flushPromises();
    expect(wrapper.emitted('confirmed')).toBeUndefined();
    wrapper.unmount();
  });

  it('stays on business settings after generation fails and allows retry', async () => {
    const { wrapper, prepareDataset, next } = render();
    prepareDataset.mockResolvedValueOnce(false);
    await next();
    await flushPromises();
    expect(wrapper.emitted('confirmed')).toBeUndefined();
    await next();
    await flushPromises();
    expect(wrapper.emitted('confirmed')).toBeUndefined();
    wrapper.unmount();
  });

  it('allows opening TLS before business configuration and shows simulation for existing data', async () => {
    const store = usePqcExperimentStore();
    store.repetitions = 0;
    const { wrapper, prepareDataset } = render();
    await wrapper.get('[data-testid="pqc-business-next"]').trigger('click');
    expect(prepareDataset).not.toHaveBeenCalled();
    expect(wrapper.emitted('confirmed')).toHaveLength(1);
    store.selectDataset('existing');
    await flushPromises();
    expect(wrapper.get('[data-testid="pqc-simulate"]').text()).toBe('模拟生成');
    wrapper.unmount();
  });
});
